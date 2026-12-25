#include "ApexSound.h"

#include "ApexAudioModel.h"
#include "ApexSoundTypes.h"
#include "ApexTunnel.h"
#include "AudioDevice.h"
#include "AudioDeviceHandle.h"
#include "Components/AudioComponent.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "HAL/PlatformTime.h"
#include "Misc/PackageName.h"
#include "Sound/SoundAttenuation.h"
#include "Sound/SoundSubmix.h"
#include "Sound/SoundWave.h"
#if __has_include("UObject/StrongObjectPtrTemplates.h")
#include "UObject/StrongObjectPtrTemplates.h"
#else
#include "UObject/StrongObjectPtr.h"
#endif
#include "UObject/UObjectGlobals.h"

#include <atomic>

namespace ApexSoundRuntime {
using namespace ApexEarth::VehicleAudio;

static_assert(std::atomic<float>::is_always_lock_free);

// The wave retains its own stream through any in-flight callback after EndPlay.
struct FStream {
    explicit FStream(Source Kind, Profile Car) : Synth(Kind, Car) {}

    Generator Synth;  // Only accessed by this wave's audio callback.
    std::atomic<float> Hz{}, Level{}, Detail{}, Texture{}, Hit{};

    void Publish(const Tone& Target, float Strike) {
        Hz.store(Target.hz, std::memory_order_relaxed);
        Level.store(Target.level, std::memory_order_relaxed);
        Detail.store(Target.detail, std::memory_order_relaxed);
        Texture.store(Target.texture, std::memory_order_relaxed);
        if (Strike > 0.f) Hit.store(Strike);
    }

    void Fill(int16* Output, int32 Needed) {
        const Tone Target{Hz.load(), Level.load(), Detail.load(), Texture.load()};
        Synth.Render(Output, Needed, Target, Hit.exchange(0.f));
    }
};

struct FReturnControl {
    std::atomic<float> Wet{};
};

class FTunnelEffect final : public FSoundEffectSubmix {
public:
    explicit FTunnelEffect(const TSharedPtr<FReturnControl, ESPMode::ThreadSafe>& InControl)
        : Control(InControl) {}

    void Init(const FSoundEffectSubmixInitData& Data) override { Tank.Init(Data.SampleRate); }
    void OnPresetChanged() override {}  // Only the atomic wet level changes during playback.
    float GetDryLevel() const override { return 0.f; }

    void OnProcessAudio(const FSoundEffectSubmixInputData& In, FSoundEffectSubmixOutputData& Out) override {
        if (!Out.AudioBuffer || !Out.AudioBuffer->Num()) return;
        if (!Control || !In.AudioBuffer || In.NumChannels <= 0 || Out.NumChannels <= 0 ||
            In.NumFrames <= 0 || In.NumFrames > In.AudioBuffer->Num() / In.NumChannels ||
            In.NumFrames > Out.AudioBuffer->Num() / Out.NumChannels) {
            FMemory::Memzero(Out.AudioBuffer->GetData(), Out.AudioBuffer->Num() * sizeof(float));
            return;
        }
        Tank.Render(In.AudioBuffer->GetData(), In.NumChannels, Out.AudioBuffer->GetData(),
                    Out.NumChannels, In.NumFrames, Control->Wet.load(std::memory_order_relaxed));
    }
private:
    TSharedPtr<FReturnControl, ESPMode::ThreadSafe> Control;
    TunnelReturn Tank;
};

// Never try to load missing optional packages: a clean checkout is supported.
template <class T>
T* OptionalAsset(const FString& Folder, const FString& Name) {
    const FString Package = Folder + TEXT("/") + Name;
    if (!FPackageName::DoesPackageExist(Package)) return nullptr;
    return LoadObject<T>(nullptr, *(Package + TEXT(".") + Name));
}

USoundWave* Recording(const FString& Folder, const FString& Name, bool bLoop = true) {
    USoundWave* Wave = OptionalAsset<USoundWave>(Folder, Name);
    if (Wave && (Wave->NumChannels != 1 || static_cast<bool>(Wave->bLooping) != bLoop)) {
        UE_LOG(LogTemp, Warning, TEXT("Apex sound: ignoring %s/%s (expected mono, looping=%d)"),
               *Folder, *Name, bLoop ? 1 : 0);
        return nullptr;
    }
    return Wave;
}

FVector Placement(const ApexEarth::CarSpec& Spec, Source Kind) {
    // Pawn pivot = centre of gravity. +X forward, +Y right, +Z up (cm).
    const double Front = 100. * Spec.frontAxleDistM;
    const double Rear = -100. * Spec.rearAxleDistM;
    const double Center = (Front + Rear) * .5;
    const double Ground = -100. * Spec.cgHeightM;
    const double Motor = Describe(Spec).rearEngine ? Rear - 25. : Front;
    switch (Kind) {
        case Source::Engine: return FVector(Motor, 0., Ground + 62.);
        case Source::Exhaust: return FVector(Center - 50. * Spec.lengthM, 0., Ground + 22.);
        case Source::Turbo: return FVector(Motor, 32., Ground + 58.);
        case Source::Wind: return FVector(Center + 52., 0., Ground + 80. * Spec.heightM);
        case Source::Rain: return FVector(Center - 15., 0., Ground + 100. * Spec.heightM);
        case Source::Impact: return FVector(0., 0., Ground + 18.);
        default: {
            const int Wheel = Index(Kind) - Index(Source::FrontLeft);
            const double Track = Wheel < 2 ? Spec.frontTrackM : Spec.rearTrackM;
            return FVector(Wheel < 2 ? Front : Rear, (Wheel % 2 ? 50. : -50.) * Track, Ground + 7.);
        }
    }
}

struct FVoice {
    Source Kind;
    int Stem = -1;
    TWeakObjectPtr<UAudioComponent> Player;
    TSharedPtr<FStream, ESPMode::ThreadSafe> Stream;
    float LastGain = -1.f, LastPitch = -1.f, LastCutoff = -1.f;
    float StrikeLevel = 0.f;
    double StrikeEnd = 0.;
    bool bRetiring = false, bSending = false;

    void Apply(const Mix& State, const Stems& Bands, float FallbackWeight,
               USoundSubmix* ReturnBus, bool bSend, double Now) {
        UAudioComponent* Component = Player.Get();
        if (!Component) return;
        const Channel& C = State[Kind];
        const bool bHit = Kind == Source::Impact;
        float Gain = C.gain;
        float Pitch = 1.f;
        if (Stream) {
            Tone Target = C.tone;
            Target.level *= FallbackWeight;
            if (bHit && Gain > 0.f && State.impact > 0.f) StrikeEnd = Now + .95;
            if (Gain <= 0.f) StrikeEnd = 0.;
            if (bHit ? Now >= StrikeEnd : !Audible(Kind, Target)) Gain = 0.f;
            if (Gain > 0.f) Stream->Publish(Target, bHit ? State.impact : 0.f);
        } else if (Stem >= 0) {
            Gain *= C.tone.level * Bands.weight[Stem];
            Pitch = State.rpm / references[Stem % bandCount];
        } else if (bHit) {
            if (State.impact > 0.f) StrikeLevel = State.impact;
            Gain *= StrikeLevel;
            Pitch = 1.12f - .21f * StrikeLevel;
        } else {
            Gain *= C.tone.level;
            if (Kind == Source::Turbo) Pitch = .64f + .76f * C.tone.level;
            if (Kind == Source::Wind) Pitch = .72f + .62f * C.tone.texture;
            if (Kind >= Source::FrontLeft && Kind <= Source::RearRight) Pitch = C.tone.hz / 780.f;
        }
        // Fade the existing multiplier, not an already-zero gain. A released
        // voice no longer asks the mixer to generate blocks of digital silence.
        if (Gain <= .000001f) {
            if (!bRetiring && Component->IsPlaying()) {
                Component->FadeOut(.018f, 0.f);
                bRetiring = true;
            }
            return;
        }
        if (bRetiring && Component->IsPlaying()) return;
        bRetiring = false;
        if (LastCutoff != C.cutoffHz) {
            Component->SetLowPassFilterFrequency(C.cutoffHz);
            LastCutoff = C.cutoffHz;
        }
        Pitch = FMath::Clamp(Pitch, .5f, 2.f);
        if (LastPitch != Pitch) {
            Component->SetPitchMultiplier(Pitch);
            LastPitch = Pitch;
        }
        if (LastGain != Gain) {
            Component->SetVolumeMultiplier(Gain);
            LastGain = Gain;
        }
        const bool bStart = bHit && !Stream ? State.impact > 0.f : !Component->IsPlaying();
        if (bStart) Component->FadeIn(bHit ? .002f : .012f, 1.f);
        if (ReturnBus && (bSending != bSend || (bStart && bSend))) {
            Component->SetSubmixSend(ReturnBus, bSend ? 1.f : 0.f);
            bSending = bSend;
        }
    }
};
}  // namespace ApexSoundRuntime

int32 UApexMotorWave::GeneratePCMData(uint8* PCMData, int32 SamplesNeeded) {
    if (!PCMData || !Stream || SamplesNeeded <= 0) return 0;
    // Write into the mixer-provided buffer directly: no refill delegate, FIFO
    // packet allocations or QueueAudio copies in the render callback.
    Stream->Fill(reinterpret_cast<int16*>(PCMData), SamplesNeeded);
    return SamplesNeeded * static_cast<int32>(sizeof(int16));
}

FSoundEffectBase* UApexTunnelPreset::CreateNewEffect() const {
    return new ApexSoundRuntime::FTunnelEffect(Control);
}

USoundEffectPreset* UApexTunnelPreset::CreateNewPreset(UObject* Outer, FName Name, EObjectFlags Flags) const {
    return NewObject<UApexTunnelPreset>(Outer, Name, Flags);
}

struct FApexSound::FImpl {
    TWeakObjectPtr<AActor> Owner;
    std::string CarId;
    bool bUseSpatialPlugin = false;
    FAudioDeviceHandle Device;
    TStrongObjectPtr<USoundSubmix> ReturnBus;
    TSharedPtr<ApexSoundRuntime::FReturnControl, ESPMode::ThreadSafe> ReturnControl;
    TArray<ApexSoundRuntime::FVoice> Voices;
    ApexEarth::VehicleAudio::Mixer Mixer;
    std::array<std::array<bool, ApexEarth::VehicleAudio::stemCount>, 2> Recorded{};
    std::array<bool, 4> RecordedRoad{};

    void Clear() {
        for (auto& Voice : Voices) {
            if (UAudioComponent* Component = Voice.Player.Get()) {
                Component->Stop();
                Component->DestroyComponent();
            }
        }
        Voices.Reset();
        if (ReturnControl) ReturnControl->Wet.store(0.f);
        if (Device.IsValid() && ReturnBus.IsValid()) Device->UnregisterSoundSubmix(ReturnBus.Get(), false);
        ReturnControl.Reset();
        ReturnBus.Reset();
        Device.Reset();
        Recorded = {};
        RecordedRoad = {};
        Mixer = {};
    }

    void Build(AActor* Actor, const ApexEarth::CarSpec& Spec) {
        using namespace ApexSoundRuntime;
        Clear();
        CarId = Spec.id;
        // The submix is private to this car and device. Its only input is the
        // sends from our mono emitters, including licensed recordings. The
        // ordinary component output keeps the spatializer and original dry path.
        Device = Actor->GetWorld()->GetAudioDevice();
        if (Device.IsValid()) {
            ReturnBus = TStrongObjectPtr<USoundSubmix>(NewObject<USoundSubmix>(GetTransientPackage(), NAME_None, RF_Transient));
            auto* Preset = NewObject<UApexTunnelPreset>(ReturnBus.Get(), NAME_None, RF_Transient);
            ReturnControl = MakeShared<FReturnControl, ESPMode::ThreadSafe>();
            Preset->Control = ReturnControl;
            ReturnBus->SubmixEffectChain.Add(Preset);
            Device->RegisterSoundSubmix(ReturnBus.Get(), true);
        }
        const FString Folder = FString(TEXT("/Game/Cars/")) + UTF8_TO_TCHAR(CarId.c_str()) + TEXT("/Audio");
        FSoundAttenuationSettings Spatial;
        Spatial.AttenuationShapeExtents = FVector(260., 0., 0.);
        Spatial.FalloffDistance = 6500.f;
        if (const USoundAttenuation* Custom = OptionalAsset<USoundAttenuation>(TEXT("/Game/Cars"), TEXT("VehicleSpatialization"))) {
            Spatial = Custom->Attenuation;
        }
        Spatial.bAttenuate = true;
        Spatial.bSpatialize = true;
        if (bUseSpatialPlugin) {
            Spatial.SpatializationAlgorithm = ESoundSpatializationAlgorithm::SPATIALIZATION_HRTF;
        }

        auto Add = [&](Source Kind, USoundWave* Wave, int Stem = -1) {
            FVoice& Voice = Voices.AddDefaulted_GetRef();
            Voice.Kind = Kind;
            Voice.Stem = Stem;
            UAudioComponent* Component = NewObject<UAudioComponent>(Actor, NAME_None, RF_Transient);
            Voice.Player = Component;
            if (!Wave) {
                const auto Feed = MakeShared<FStream, ESPMode::ThreadSafe>(Kind, Describe(Spec));
                Voice.Stream = Feed;
                auto* Procedural = NewObject<UApexMotorWave>(Component, NAME_None, RF_Transient);
                Procedural->Stream = Feed;
                Procedural->SetSampleRate(sampleRate);
                Procedural->NumChannels = 1;
                Procedural->Duration = INDEFINITELY_LOOPING_DURATION;
                Procedural->bLooping = true;
                Wave = Procedural;
            }
            Component->SetAutoActivate(false);
            Component->bAutoDestroy = false;
            Component->bStopWhenOwnerDestroyed = true;
            Component->bAllowSpatialization = true;
            Component->SetupAttachment(Actor->GetRootComponent());
            Component->SetRelativeLocation(Placement(Spec, Kind));
            Component->AdjustAttenuation(Spatial);
            Component->SetLowPassFilterEnabled(true);
            Component->SetSound(Wave);
            Component->RegisterComponent();
        };

        for (Source Kind : {Source::Engine, Source::Exhaust}) {
            auto& Present = Recorded[Index(Kind)];
            for (int Stem = 0; Stem < stemCount; ++Stem) {
                const FString Name = FString::Printf(TEXT("%s_%s_%d"),
                    Kind == Source::Engine ? TEXT("Engine") : TEXT("Exhaust"),
                    Stem < bandCount ? TEXT("Load") : TEXT("Coast"),
                    static_cast<int>(references[Stem % bandCount]));
                if (USoundWave* Wave = Recording(Folder, Name)) {
                    Add(Kind, Wave, Stem);
                    Present[Stem] = true;
                }
            }
            if (std::find(Present.begin(), Present.end(), false) != Present.end()) Add(Kind, nullptr);
        }
        if (Describe(Spec).turbo) Add(Source::Turbo, Recording(Folder, TEXT("Turbo")));
        static const TCHAR* const RoadNames[]{TEXT("Road_FL"), TEXT("Road_FR"), TEXT("Road_RL"), TEXT("Road_RR")};
        for (int i = 0; i < 4; ++i) {
            if (USoundWave* Wave = Recording(Folder, RoadNames[i])) {
                Add(Tire(i), Wave);
                RecordedRoad[i] = true;
            }
            Add(Tire(i), nullptr);  // Keep independent skid cues on recorded road beds too.
        }
        Add(Source::Wind, Recording(Folder, TEXT("Wind")));
        Add(Source::Rain, Recording(Folder, TEXT("Rain")));
        Add(Source::Impact, Recording(Folder, TEXT("Impact"), false));
    }
};

FApexSound::FApexSound() = default;
FApexSound::~FApexSound() = default;  // Registered components also stop on owner destruction.

void FApexSound::Initialize(AActor* Owner) {
    Stop();
    if (!IsValid(Owner) || !Owner->GetRootComponent() || IsRunningDedicatedServer()) return;
    Impl = MakeUnique<FImpl>();
    Impl->Owner = Owner;
}

void FApexSound::SetSpatialPlugin(bool bUsePlugin) {
    if (!Impl || Impl->bUseSpatialPlugin==bUsePlugin) return;
    Impl->Clear();
    Impl->bUseSpatialPlugin=bUsePlugin;
}

void FApexSound::SetTunnelMix(float Mix) {
    TunnelMix = ApexEarth::VehicleAudio::Unit(Mix);
}

void FApexSound::Update(const ApexEarth::TelemetryFrame& Frame, const ApexEarth::CarSpec& Spec,
                        float EngineGain, float RoadGain, float MasterGain, bool bCockpit) {
    using namespace ApexEarth::VehicleAudio;
    if (!Impl) return;
    AActor* Owner = Impl->Owner.Get();
    if (!Owner || !Owner->GetRootComponent() || !Owner->GetWorld()) return;
    if (Impl->Voices.IsEmpty() || Impl->CarId != Spec.id) Impl->Build(Owner, Spec);
    const Mix State = Impl->Mixer.Update(Frame, Spec, EngineGain, RoadGain, MasterGain, bCockpit);
    const Stems Bands(State.rpm, State.load);
    const float Wet = State.tunnel * TunnelMix;
    if (Impl->ReturnControl) Impl->ReturnControl->Wet.store(Wet, std::memory_order_relaxed);
    const double Now = FPlatformTime::Seconds();
    for (auto& Voice : Impl->Voices) {
        float Weight = 1.f;
        if (Voice.Stream && IsMotor(Voice.Kind)) {
            Weight = Bands.Missing(Impl->Recorded[Index(Voice.Kind)]);
        } else if (Voice.Stream && Voice.Kind >= Source::FrontLeft && Voice.Kind <= Source::RearRight) {
            Weight = Impl->RecordedRoad[Index(Voice.Kind) - Index(Source::FrontLeft)] ? 0.f : 1.f;
        }
        Voice.Apply(State, Bands, Weight, Impl->ReturnBus.Get(), Wet > 0.f, Now);
    }
}

void FApexSound::Stop() {
    if (Impl) Impl->Clear();
    Impl.Reset();
}
