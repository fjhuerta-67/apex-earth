#pragma once

#include "CoreMinimal.h"
#include "Sound/SoundEffectSubmix.h"
#include "Sound/SoundWaveProcedural.h"
#include "ApexSoundTypes.generated.h"

namespace ApexSoundRuntime {
struct FStream;
struct FReturnControl;
}

// These runtime-only objects give the UE mixer ownership of each PCM producer
// and the vehicle's wet-only submix. Neither callback references the pawn.
UCLASS(Transient)
class UApexMotorWave final : public USoundWaveProcedural {
    GENERATED_BODY()
public:
    TSharedPtr<ApexSoundRuntime::FStream, ESPMode::ThreadSafe> Stream;
    virtual int32 GeneratePCMData(uint8* PCMData, int32 SamplesNeeded) override;
};

UCLASS(Transient)
class UApexTunnelPreset final : public USoundEffectSubmixPreset {
    GENERATED_BODY()
public:
    TSharedPtr<ApexSoundRuntime::FReturnControl, ESPMode::ThreadSafe> Control;
    virtual void Init() override {}    // Override PURE_VIRTUAL base without calling Super::Init().
    virtual void OnInit() override {}  // No mutable preset settings; Control is assigned before registration.
    virtual FSoundEffectBase* CreateNewEffect() const override;
    virtual USoundEffectPreset* CreateNewPreset(UObject* Outer, FName Name, EObjectFlags Flags) const override;
    virtual UClass* GetSupportedClass() const override { return StaticClass(); }
};
