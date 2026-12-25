#include "ApexGame.h"

#include "ApexRoutePlanner.h"
#include "Camera/CameraComponent.h"
#include "Components/SceneComponent.h"
#include "Components/SpotLightComponent.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerStart.h"
#include "EngineUtils.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformProcess.h"
#include "HAL/PlatformTime.h"
#include "HttpModule.h"
#include "Interfaces/IHttpResponse.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/FileHelper.h"
#include "Misc/Guid.h"
#include "Misc/Paths.h"
#include "Serialization/JsonSerializer.h"

#include <algorithm>

AApexGameMode::AApexGameMode()
{
    DefaultPawnClass = AApexDriver::StaticClass();
    HUDClass = AApexHUD::StaticClass();
}

void AApexGameMode::InitGame(const FString &MapName, const FString &Options, FString &ErrorMessage)
{
    Super::InitGame(MapName, Options, ErrorMessage);
    TActorIterator<APlayerStart> Start(GetWorld());
    if (!Start)
        GetWorld()->SpawnActor<APlayerStart>();
}

AApexDriver::AApexDriver()
{
    PrimaryActorTick.bCanEverTick = true;
    SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("Chassis")));
    View = CreateDefaultSubobject<UCameraComponent>(TEXT("DriverEye"));
    View->SetupAttachment(RootComponent);
    for (int32 I = 0; I < 2; ++I)
    {
        auto *Light = CreateDefaultSubobject<USpotLightComponent>(I ? TEXT("RightLamp") : TEXT("LeftLamp"));
        Light->SetupAttachment(RootComponent);
        Light->SetInnerConeAngle(13);
        Light->SetOuterConeAngle(29);
        Light->SetAttenuationRadius(10500);
        Light->SetCastShadows(false);
        Light->SetLightColor(FLinearColor(1.f, .91f, .77f));
        Light->SetVolumetricScatteringIntensity(.34f);
        Lamps.Add(Light);
    }
}

void AApexDriver::Notify(const FString &Message)
{
    Notice = Message;
    NoticeUntil = FPlatformTime::Seconds() + 4.5;
}

void AApexDriver::BeginPlay()
{
    Super::BeginPlay();
    Keys = {EKeys::W, EKeys::S, EKeys::A, EKeys::D, EKeys::E, EKeys::Q, EKeys::SpaceBar, EKeys::LeftShift};
    EKeys::GetAllKeys(AvailableKeys);
    ScanContent();
    Preferences(false);
    Audio.Initialize(this);
    Audio.SetSpatialPlugin(bUseSpatialPlugin);
    ApplyVideo();
    if (!LoadStage(PendingRoute))
    {
        RouteIndex = INDEX_NONE;
        if (Routes.IsEmpty())
            PendingRoute = INDEX_NONE;
        // Always provide a playable calibration strip, even with no server and no exported routes.
        Package.track = ApexEarth::CreateFlatTestTrack(3000, 4.2);
        Package.track.name = "Calibration straight";
        ApexEarth::BuildUe5RoadMeshes(Package);
        Stage.Build(GetWorld(), Package, nullptr);
        Package.ReleaseMeshStaging();
        CurrentStageName = UTF8_TO_TCHAR(Package.track.name.c_str());
        SelectCar(CarIndex);
        ApplyWeather();
        Notify(TEXT("Calibration straight · choose Plan a road to compile a stage."));
    }
    SetPage(EApexPage::Main);
}

void AApexDriver::ScanContent()
{
    Cars = ApexEarth::FactoryGarage();
    IFileManager &Files = IFileManager::Get();
    const FString Saved = FPaths::ConvertRelativePathToFull(FPaths::ProjectSavedDir());
    const FString Mods = FPaths::Combine(Saved, TEXT("CarPacks"));
    Files.MakeDirectory(*Mods, true);
    TArray<FString> Packs;
    Files.FindFiles(Packs, *FPaths::Combine(Mods, TEXT("*.car")), true, false);
    Packs.Sort();
    for (const auto &Name : Packs)
    {
        FString File = FPaths::Combine(Mods, Name);
        FString Data;
        std::string Error;
        if (Files.FileSize(*File) > 32768 || !FFileHelper::LoadFileToString(Data, *File) ||
            !ApexEarth::AddCarPack(TCHAR_TO_UTF8(*Data), Cars, Error))
        {
            UE_LOG(LogTemp, Warning, TEXT("Ignoring car %s: %s"), *Name, UTF8_TO_TCHAR(Error.c_str()));
            Notify(TEXT("Car pack rejected: ") + Name);
        }
    }
    for (const auto &Entry : Cars)
    {
        uint32 C = Entry.paints.front();
        Paints.Emplace(uint8(C >> 16), uint8(C >> 8), uint8(C), 255);
    }
    TSet<FString> Seen;
    TArray<FString> Roots = {FPaths::Combine(Saved, TEXT("Tracks")),
                             FPaths::Combine(FPaths::ProjectContentDir(), TEXT("Tracks"))};
#if WITH_EDITOR
    Roots.Add(FPaths::Combine(FPaths::ProjectDir(), TEXT("../track-compiler/compiled")));
#endif
    for (const FString &Path : Roots)
    {
        const FString Root = FPaths::ConvertRelativePathToFull(Path);
        TArray<FString> Dirs;
        Files.FindFiles(Dirs, *FPaths::Combine(Root, TEXT("*")), false, true);
        Dirs.Sort();
        for (const auto &Dir : Dirs)
        {
            const FString Folder = FPaths::Combine(Root, Dir);
            std::string IdUtf8, NameUtf8;
            if (!ApexEarth::ReadStageSummary(TCHAR_TO_UTF8(*Folder), IdUtf8, NameUtf8))
                continue;
            const FString ID = UTF8_TO_TCHAR(IdUtf8.c_str());
            const FString Name = UTF8_TO_TCHAR(NameUtf8.c_str());
            if (Seen.Contains(ID))
                continue;
            Seen.Add(ID);
            if (ID.StartsWith(TEXT("autopista-95d")))
                PendingRoute = Routes.Num();
            Routes.Add(FApexRoute{Name, Folder});
        }
    }
}

bool AApexDriver::LoadStage(int32 Index)
{
    if (!Routes.IsValidIndex(Index))
        return false;
    const FString &Folder = Routes[Index].Directory;
    std::string Error;
    ApexEarth::LoadedTrackPackage Next;
    FString Json;
    TSharedPtr<FJsonObject> Data;
    if (!ApexEarth::LoadRmTrackFromDirectory(TCHAR_TO_UTF8(*Folder), Next, Error) ||
        !FFileHelper::LoadFileToString(Json, *FPaths::Combine(Folder, TEXT("meta.json"))) ||
        !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Json), Data) || !Data)
    {
        UE_LOG(LogTemp, Error, TEXT("Stage load failed: %s"), UTF8_TO_TCHAR(Error.c_str()));
        Notify(TEXT("Could not read this stage. Choose a different one."));
        return false;
    }
    RouteIndex = PendingRoute = Index;
    HeightTrim = 0;
    Session.Reset(); // Stop and join the previous car's worker before replacing the stage.
    Package = MoveTemp(Next);
    CurrentStageName = UTF8_TO_TCHAR(Package.track.name.c_str());
    // Discard the full JSON tree after building the scenery. The HUD only needs ordered cues.
    Cues.Reset();
    const TArray<TSharedPtr<FJsonValue>>* Raw = nullptr;
    if (Data->TryGetArrayField(TEXT("navCues"), Raw)) {
        Cues.Reserve(Raw->Num());
        for (const auto& Item : *Raw) {
            FApexCue Cue{};
            if (Item && Item->Type == EJson::Object && Item->AsObject()->TryGetNumberField(TEXT("s"), Cue.Station) &&
                Item->AsObject()->TryGetStringField(TEXT("instruction"), Cue.Instruction) && !Cue.Instruction.IsEmpty()) {
                Cue.Instruction.LeftInline(75);
                Cues.Add(MoveTemp(Cue));
            }
        }
        Cues.StableSort([](const FApexCue& A, const FApexCue& B){return A.Station < B.Station;});
    }
    Stage.Build(GetWorld(), Package, Data);
    Package.ReleaseMeshStaging();
    Data.Reset();
    SelectCar(CarIndex);
    ApplyWeather();
    if (bStreaming && !Stage.Stream(true, Package, HeightTrim, Detail))
    {
        bStreaming = false;
        Notify(TEXT("Streaming unavailable · using local scenery"));
    }
    return true;
}

void AApexDriver::SelectCar(int32 Index)
{
    CarIndex = Index;
    const auto &Spec = Cars[Index].spec;
    if (!Session) {
        Session = MakeUnique<ApexEarth::PhysicsRunner>(Spec, Package.track);
        // The worker owns the driving spline; only scalar metadata and cutouts remain here.
        std::vector<float>().swap(Package.track.samples);
    } else {
        Session->SwitchCar(Spec);
    }
    Session->SetWetness(WeatherMode == 3 ? 0.95 : 0.);
    Frame = Session->Frame();
    Visuals.Build(this, Spec, FLinearColor::FromSRGBColor(Paints[Index]));
    for (int32 I = 0; I < Lamps.Num(); ++I)
    {
        Lamps[I]->SetRelativeLocation(FVector((Spec.lengthM + Spec.frontAxleDistM - Spec.rearAxleDistM) * 50. + 5.,
                                              (I ? 1 : -1) * Spec.widthM * 35., (0.66 - Spec.cgHeightM) * 100.));
        Lamps[I]->SetRelativeRotation(FRotator(-3, I ? 2 : -2, 0));
    }
}
void AApexDriver::ApplyOptics()
{
    // Keep UE's single HDR/TSR pipeline. Subtle lens bloom only: no stacked
    // sharpening filters, fake chromatic fringes, or motion blur across gauges.
    auto& FX = View->PostProcessSettings;
    FX.bOverride_AutoExposureSpeedUp = FX.bOverride_AutoExposureSpeedDown = true;
    FX.AutoExposureSpeedUp = 4.5f;
    FX.AutoExposureSpeedDown = 2.5f;
    FX.bOverride_BloomIntensity = FX.bOverride_BloomThreshold = true;
    FX.BloomThreshold = -1.f;
    FX.BloomIntensity = bLens ? (WeatherMode == 2 ? .27f : .18f) : 0.f;
    FX.bOverride_VignetteIntensity = FX.bOverride_LensFlareIntensity = true;
    FX.VignetteIntensity = bLens ? .12f : 0.f;
    FX.LensFlareIntensity = bLens && Graphics >= 3 && WeatherMode == 1 ? .035f : 0.f;
    FX.bOverride_MotionBlurAmount = FX.bOverride_SceneFringeIntensity = true;
    FX.MotionBlurAmount = FX.SceneFringeIntensity = 0.f;
}

void AApexDriver::ApplyWeather()
{
    Stage.Weather(WeatherMode, bVolumetricFog);
    ApplyOptics();
    if (Session)
        Session->SetWetness(WeatherMode == 3 ? .95 : 0.);
}
void AApexDriver::ApplyAids()
{
    if (Session)
        Session->SetAids(Cars[CarIndex].spec.defaultSetup);
}
void AApexDriver::CyclePaint(int32 Step)
{
    const auto &Colors = Cars[CarIndex].paints;
    const FColor C = Paints[CarIndex];
    const uint32 Old = (uint32(C.R) << 16) | (uint32(C.G) << 8) | C.B;
    const int32 N = static_cast<int32>(Colors.size());
    int32 Index = static_cast<int32>(std::find(Colors.begin(), Colors.end(), Old) - Colors.begin());
    if (Index == N)
        Index = Step > 0 ? -1 : 0;
    const uint32 RGB = Colors[(Index + Step + N) % N];
    Paints[CarIndex] = FColor(uint8(RGB >> 16), uint8(RGB >> 8), uint8(RGB));
    Visuals.SetPaint(FLinearColor::FromSRGBColor(Paints[CarIndex]));
}

// Export only the selected route. The compiler never writes into the user's game;
// the ZIP can be reviewed and installed via Content Manager or by hand.
void AApexDriver::ExportToAssettoCorsa()
{
    if (TrackExport) {
        Notify(TEXT("Assetto Corsa export already running"));
        return;
    }
    if (!Routes.IsValidIndex(PendingRoute)) {
        Notify(TEXT("Choose or compile a real road first"));
        return;
    }
    std::string Id, StageName;
    if (!ApexEarth::ReadStageSummary(TCHAR_TO_UTF8(*Routes[PendingRoute].Directory), Id, StageName) ||
        Id.empty() || Id.size() > 80 || Id.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789-") != std::string::npos) {
        Notify(TEXT("Invalid track ID"));
        return;
    }
    const FString Slug = UTF8_TO_TCHAR(Id.c_str());
    FString Endpoint = TEXT("http://127.0.0.1:8000");
    GConfig->GetString(TEXT("ApexEarth"), TEXT("Compiler"), Endpoint, GEngineIni);
    TrackExport = FHttpModule::Get().CreateRequest();
    TrackExport->SetURL(Endpoint + TEXT("/api/tracks/") + Slug + TEXT("/assetto-corsa.zip"));
    TrackExport->SetVerb(TEXT("GET"));
    TrackExport->SetTimeout(240.f);
    TrackExport->OnProcessRequestComplete().BindWeakLambda(this,
        [this, Slug](FHttpRequestPtr Request, FHttpResponsePtr Response, bool bOK) {
            if (TrackExport != Request) return;
            TrackExport.Reset();
            if (Page == EApexPage::Main) RebuildRows();
            if (!bOK || !Response || Response->GetResponseCode() != 200) {
                Notify(Response && Response->GetResponseCode() == 404
                    ? TEXT("Road missing in compiler. Recompile this stage first.")
                    : TEXT("Export failed. Start the local route service and retry."));
                return;
            }
            const auto& Zip = Response->GetContent();
            const FString Dest = FPaths::ConvertRelativePathToFull(FPaths::Combine(FPaths::ProjectSavedDir(), TEXT("Exports")));
            const FString File = FPaths::Combine(Dest, Slug + TEXT("-AC-") + FGuid::NewGuid().ToString(EGuidFormats::Digits) + TEXT(".zip"));
            if (Zip.Num() < 22 || Zip.Num() > 256*1024*1024 || Zip[0] != 'P' || Zip[1] != 'K' ||
                Zip[2] != 3 || Zip[3] != 4 || !IFileManager::Get().MakeDirectory(*Dest, true) ||
                !FFileHelper::SaveArrayToFile(Zip, *File, &IFileManager::Get(), FILEWRITE_NoReplaceExisting)) {
                Notify(TEXT("No AC package saved. Check the compiler and free space."));
                return;
            }
            Notify(TEXT("AC track ZIP saved in Saved/Exports. Use Practice with one car."));
#if PLATFORM_WINDOWS
            if (Page != EApexPage::Closed) FPlatformProcess::ExploreFolder(*File);
#endif
        });
    Notify(TEXT("Building Assetto Corsa track: ") + Routes[PendingRoute].Name);
    if (Page == EApexPage::Main) RebuildRows();
    const auto Start = TrackExport;
    if (!Start->ProcessRequest() && Start == TrackExport) {
        TrackExport.Reset();
        Notify(TEXT("Could not start AC export"));
    }
}

void AApexDriver::OpenPlanner()
{
    if (Planner || !GetWorld()->GetGameViewport())
        return;
    FString Endpoint = TEXT("http://127.0.0.1:8000");
    GConfig->GetString(TEXT("ApexEarth"), TEXT("Compiler"), Endpoint, GEngineIni);
    SAssignNew(Planner, SApexRoutePlanner)
        .Endpoint(Endpoint)
        .OnBack(FSimpleDelegate::CreateUObject(this, &AApexDriver::ClosePlanner))
        .OnReady(FSimpleDelegate::CreateUObject(this, &AApexDriver::AcceptRoute));
    GetWorld()->GetGameViewport()->AddViewportWidgetContent(Planner.ToSharedRef(), 30);
}
void AApexDriver::ClosePlanner()
{
    if (!Planner)
        return;
    Planner->Cancel();
    if (auto *Viewport = GetWorld()->GetGameViewport())
        Viewport->RemoveViewportWidgetContent(Planner.ToSharedRef());
    Planner.Reset();
    SetPage(EApexPage::Main);
}
void AApexDriver::AcceptRoute()
{
    if (!Planner)
        return;
    const int32 NewIndex = Routes.Add(FApexRoute{Planner->ReadyName, Planner->ReadyPath});
    ClosePlanner();
    if (LoadStage(NewIndex))
        SetPage(EApexPage::Closed);
    else
        Routes.Pop();
}
void AApexDriver::SetPhoto(bool Active)
{
    bPhoto = Active;
    if (bPhoto && Session) { Session->Pause(); Frame=Session->Frame(); }
    OrbitYaw = 145;
    OrbitPitch = 12;
    OrbitDistance = 560;
}
void AApexDriver::Drive(APlayerController *PC)
{
    auto Hit = [PC](FKey K) { return PC->WasInputKeyJustPressed(K); };
    if (Hit(EKeys::P))
        SetPhoto(!bPhoto);
    if (bPhoto)
        return;
    if (Hit(EKeys::C) || Hit(EKeys::Gamepad_FaceButton_Top))
        CameraMode = (CameraMode + 1) % 3;
    if (Hit(EKeys::V))
    {
        WeatherMode = (WeatherMode + 1) % 4;
        ApplyWeather();
    }
    if (Hit(EKeys::Tab))
        SelectCar((CarIndex + 1) % static_cast<int32>(Cars.size()));
    if (Hit(EKeys::R) || Hit(EKeys::Gamepad_Special_Left))
        Session->Restart();
    if (Hit(EKeys::BackSpace) || Hit(EKeys::Gamepad_FaceButton_Left))
    {
        const double Seconds = Session->Rewind();
        if (Seconds > 0)
            Notify(FString::Printf(TEXT("Rewind  %.1f s"), Seconds));
    }
    if (Hit(EKeys::RightBracket))
        HeightTrim = FMath::Min(120.f, HeightTrim + 0.5f);
    if (Hit(EKeys::LeftBracket))
        HeightTrim = FMath::Max(-120.f, HeightTrim - 0.5f);
    auto Held = [PC](FKey Key) { return PC->IsInputKeyDown(Key); };
    ApexEarth::DriverInput Input;
    Input.throttle =
        Held(Keys[0]) || Held(EKeys::Up) ? 1. : PC->GetInputAnalogKeyState(EKeys::Gamepad_RightTriggerAxis);
    Input.brake =
        Held(Keys[1]) || Held(EKeys::Down) ? 1. : PC->GetInputAnalogKeyState(EKeys::Gamepad_LeftTriggerAxis);
    const double Stick = PC->GetInputAnalogKeyState(EKeys::Gamepad_LeftX);
    const double Dead = Deadzone * .01;
    const double Analog = FMath::Max(0., FMath::Abs(Stick) - Dead) / (1. - Dead);
    int Digital = int(Held(Keys[3]) || Held(EKeys::Right)) - int(Held(Keys[2]) || Held(EKeys::Left));
    Input.steer = Digital ? double(Digital) : FMath::Sign(Stick) * Analog * Analog;
    Input.shiftUp = Hit(Keys[4]) || Hit(EKeys::Gamepad_RightShoulder);
    Input.shiftDown = Hit(Keys[5]) || Hit(EKeys::Gamepad_LeftShoulder);
    Input.handbrake = Held(Keys[6]) || Held(EKeys::Gamepad_FaceButton_Right);
    Input.clutch = Held(Keys[7]);
    Frame = Session->Drive(Input, bSpeedAssist && (Digital != 0 || Analog == 0), Response * .01);
}

void AApexDriver::UpdateCamera(APlayerController *PC, float Delta)
{
    const bool Preview = Page == EApexPage::Garage || Page == EApexPage::Main;
    const bool Cabin = !bPhoto && !Preview && CameraMode == 0;
    Visuals.Update(Frame, Cabin);
    if (bPhoto || Preview)
    {
        if (bPhoto)
        {
            float X, Y;
            PC->GetInputMouseDelta(X, Y);
            OrbitYaw += X * .28f;
            OrbitPitch = FMath::Clamp(OrbitPitch + Y * .25f, 1.f, 85.f);
            OrbitDistance =
                FMath::Clamp(OrbitDistance - PC->GetInputAnalogKeyState(EKeys::MouseWheelAxis) * 60.f, 260.f, 7500.f);
        }
        else
            OrbitYaw += Delta * 4.f;
        const FRotator Aim(-OrbitPitch, OrbitYaw + 180.f, 0);
        const FVector SideOffset =
            Page == EApexPage::Garage ? Aim.RotateVector(FVector(0, -140, 0)) : FVector::ZeroVector;
        View->SetRelativeLocationAndRotation(FVector(0, 0, 28) + SideOffset - Aim.Vector() * OrbitDistance, Aim);
        View->SetFieldOfView(62.f);
    }
    else if (Cabin)
    {
        const double Sway = FMath::Clamp(-Frame.latG * 1.6, -4., 4.);
        const double Bump = FMath::Clamp(Frame.vertG - 1., -1., 1.) * .9;
        View->SetRelativeLocationAndRotation(Visuals.EyeLocation() + FVector(0, Sway, Bump),
                                             FRotator(-6. - Frame.longG, Frame.steer * 6., 0));
        View->SetFieldOfView(static_cast<float>(FieldOfView));
    }
    else
    {
        View->SetRelativeLocationAndRotation(CameraMode == 1 ? FVector(100, 0, 85) : FVector(-625, 0, 190),
                                             FRotator(CameraMode == 1 ? -5. : -10., 0, 0));
        View->SetFieldOfView(CameraMode == 1 ? 80.f : 73.f);
    }
}

void AApexDriver::Tick(float Delta)
{
    Super::Tick(Delta);
    auto *PC = Cast<APlayerController>(GetController());
    if (!Session) return;
    if (!PC) {
        Session->Pause();
        return;
    }
    if (!Planner)
    {
        if (Page != EApexPage::Closed)
            MenuInput(PC);
        else if (PC->WasInputKeyJustPressed(EKeys::Escape) || PC->WasInputKeyJustPressed(EKeys::F10) ||
                 PC->WasInputKeyJustPressed(EKeys::Gamepad_Special_Right))
        {
            if (bPhoto)
                SetPhoto(false);
            else
                SetPage(EApexPage::Main);
        }
        else
            Drive(PC);
    }
    auto Convert = [](ApexEarth::Vec3 V) { return FVector(V.x, V.z, V.y); };
    const auto Forward = Convert(ApexEarth::RotateVec(Frame.quat, {0, 0, -1}));
    const auto Up = Convert(ApexEarth::RotateVec(Frame.quat, {0, 1, 0}));
    SetActorLocationAndRotation(Convert(Frame.pos) * 100., FRotationMatrix::MakeFromXZ(Forward, Up).ToQuat());
    Stage.Update(Frame.pos, HeightTrim, Detail);
    const bool Tunnel = (Frame.segmentFlags & ApexEarth::SegmentFlags::Tunnel) != 0;
    const float Darkness = Tunnel || WeatherMode == 2 ? 1.f : WeatherMode == 1 ? .40f : WeatherMode == 3 ? .60f : 0.f;
    if (PreviousLamp != Darkness) {
        PreviousLamp = Darkness;
        for (USpotLightComponent* Lamp : Lamps) Lamp->SetIntensity(Darkness * 85000.f);
    }
    Visuals.SetLighting(Darkness);
    UpdateCamera(PC, Delta);
    Audio.SetTunnelMix(TunnelMix * .01f);
    Audio.Update(Frame, Cars[CarIndex].spec, MotorGain * .01f, RoadGain * .01f,
                 (Page == EApexPage::Closed && !bPhoto && !Frame.finished) ? MasterGain * .01f : 0.f,
                 CameraMode == 0);
}

FString AApexDriver::Guidance() const
{
    if (Cues.IsEmpty()) return CurrentStageName;
    const FApexCue* End = Cues.GetData() + Cues.Num();
    const FApexCue* Next = std::upper_bound(Cues.GetData(), End, Frame.trackS,
        [](double S, const FApexCue& Cue){return S < Cue.Station;});
    if (Next!=End && Next->Station - Frame.trackS <= 500.)
        return FString::Printf(TEXT("%.0f m   /   %s"), Next->Station - Frame.trackS, *Next->Instruction);
    return CurrentStageName;
}
void AApexDriver::EndPlay(const EEndPlayReason::Type Why)
{
    Session.Reset();
    if (TrackExport) {
        TrackExport->OnProcessRequestComplete().Unbind();
        TrackExport->CancelRequest();
        TrackExport.Reset();
    }
    ClosePlanner();
    Audio.Stop();
    Visuals.Clear();
    Stage.Clear();
    Super::EndPlay(Why);
}
