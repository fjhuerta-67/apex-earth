#pragma once
#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "GameFramework/Pawn.h"
#include "InputCoreTypes.h"
#include "Interfaces/IHttpRequest.h"
#include "ApexCarPack.h"
#include "ApexCarVisuals.h"
#include "ApexPhysicsRunner.h"
#include "ApexSound.h"
#include "ApexStage.h"
#include "ApexGame.generated.h"

class SApexRoutePlanner;
class UCameraComponent;
class USpotLightComponent;
class FJsonObject;

UCLASS()
class AApexGameMode : public AGameModeBase
{
    GENERATED_BODY()
  public:
    AApexGameMode();
    virtual void InitGame(const FString &MapName, const FString &Options, FString &ErrorMessage) override;
};

UCLASS()
class AApexHUD : public AHUD
{
    GENERATED_BODY()
  public:
    virtual void DrawHUD() override;
};

enum class EApexPage
{
    Closed,
    Main,
    Garage,
    Controls,
    Video,
    Sound,
    World
};
struct FApexRow
{
    FString Label, Value;
    TFunction<void(int32)> Adjust;
};
struct FApexRoute
{
    FString Name, Directory;
};
struct FApexCue
{
    double Station;
    FString Instruction;
};

UCLASS()
class AApexDriver : public APawn
{
    GENERATED_BODY()
    friend class AApexHUD;

  public:
    AApexDriver();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Why) override;

  private:
    UPROPERTY() TObjectPtr<UCameraComponent> View;
    UPROPERTY() TArray<TObjectPtr<USpotLightComponent>> Lamps;
    FApexStage Stage;
    FApexCarVisuals Visuals;
    FApexSound Audio;
    TSharedPtr<SApexRoutePlanner> Planner;
    FHttpRequestPtr TrackExport;
    TArray<FApexCue> Cues;
    FString CurrentStageName;
    ApexEarth::LoadedTrackPackage Package;
    TUniquePtr<ApexEarth::PhysicsRunner> Session;
    ApexEarth::TelemetryFrame Frame;
    std::vector<ApexEarth::CarEntry> Cars;
    TArray<FColor> Paints;
    TArray<FApexRoute> Routes;
    int32 CarIndex = 0, RouteIndex = 0, PendingRoute = 0;
    int32 CameraMode = 0, WeatherMode = 0, Detail = 8, FieldOfView = 86, Response = 100, Deadzone = 9;
    int32 MasterGain = 80, MotorGain = 90, RoadGain = 75, TunnelMix = 75;
    int32 PeakNits = 1000, FrameCap = 120, RenderScale = 100, Sharpen = 15;
    int32 Anisotropy = 4; // log2; 4 selects 16x filtering.
    bool bLens = true, bVolumetricFog = true;
    float PreviousLamp = -1.f;
    int32 Graphics = 3, Cursor = 0, Rebinding = -1;
    bool bStreaming = false, bVSync = false, bHDR = false, bRayTracing = true, bHud = true, bPhoto = false;
    bool bSpeedAssist = true, bUseSpatialPlugin = false;
    float HeightTrim = 0, OrbitYaw = 145, OrbitPitch = 12, OrbitDistance = 560;
    double NoticeUntil = 0;
    FString Notice;
    EApexPage Page = EApexPage::Main;
    TArray<FApexRow> Rows;
    TArray<FKey> Keys;
    TArray<FKey> AvailableKeys;
    FVector2D MouseLast{-1, -1};
    void ScanContent();
    bool LoadStage(int32 Index);
    void SelectCar(int32 Index);
    void ApplyWeather();
    void ApplyAids();
    void ApplyVideo();
    void ApplyOptics();
    void CyclePaint(int32 Step);
    void ExportToAssettoCorsa();
    void OpenPlanner();
    void ClosePlanner();
    void AcceptRoute();
    void Notify(const FString &Message);
    void SetPage(EApexPage Next);
    void SetPhoto(bool Active);
    void MenuInput(APlayerController *PC);
    void RebuildRows();
    void ChangeRow(int32 Delta);
    void Preferences(bool bSave);
    void UpdateCamera(APlayerController *PC, float Delta);
    void Drive(APlayerController *PC);
    FString Guidance() const;
};
