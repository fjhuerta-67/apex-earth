#pragma once

#include "CoreMinimal.h"

class APawn;
class USceneComponent;
class UMaterialInstanceDynamic;
namespace ApexEarth
{
struct CarSpec;
struct TelemetryFrame;
}

// Game thread only. The pawn owns the registered components; this non-UObject
// only tracks weak handles. Build after creating the pawn's root component.
class FApexCarVisuals
{
public:
    void Build(APawn* Owner, const ApexEarth::CarSpec& Spec, FLinearColor Paint);
    void SetPaint(FLinearColor Paint);
    // 0 = daylight, 1 = dark. Safe to submit every render frame.
    void SetLighting(float Darkness);
    void Update(const ApexEarth::TelemetryFrame& Frame, bool bCockpit);
    void Clear();
    FVector EyeLocation() const { return Eye; }

private:
    TArray<TWeakObjectPtr<USceneComponent>> Parts;
    TArray<TWeakObjectPtr<UMaterialInstanceDynamic>> Paints;
    TWeakObjectPtr<UMaterialInstanceDynamic> HeadLamps, Projectors, Markers, TailLamps, StopLamps;
    TWeakObjectPtr<UMaterialInstanceDynamic> GaugeLights, PointerLights;
    void ApplyBrakeGlow();
    int32 LightingLevel = -1;
    bool bBraking = false;
    bool bPainted = false;
    FLinearColor AppliedPaint{0, 0, 0, 0};
    TWeakObjectPtr<USceneComponent> Wheels[4];
    FVector Hubs[4]{};
    TWeakObjectPtr<USceneComponent> Glazing, Steering, Spoiler;
    TWeakObjectPtr<USceneComponent> CatalogExterior, CockpitProxy;
    FQuat ColumnRotation = FQuat::Identity;
    FVector Eye = FVector::ZeroVector;
    FVector SpoilerBase = FVector::ZeroVector;
    double LockRadians = 0;
    // Compare against the last pose actually submitted, not the last sample:
    // small movements accumulate rather than disappearing at low speed.
    struct FWheelPose
    {
        double Travel = 0, Spin = 0, Steer = 0, Camber = 0;
    };
    FWheelPose WheelPoses[4];
    double SteeringInput = 0;
    double WingLift = 0;
    bool bGlassHidden = false;
    bool bUseBasicPaint = false;

    enum EDial { Rpm, Speed, Fuel, BrakeTemperature, Throttle, DialCount };
    struct FNeedle
    {
        TWeakObjectPtr<USceneComponent> Part;
        FQuat Base = FQuat::Identity;
        double Limit = 1;
        double Fraction = -1;
    };
    FNeedle Dials[DialCount];
};
