#pragma once

#include "CoreMinimal.h"
#include "RmTrackLoader.h"

class ACesium3DTileset;
class FJsonObject;
class UDirectionalLightComponent;
class UExponentialHeightFogComponent;
class USkyLightComponent;
class UMaterialInstanceDynamic;

// World geometry lives separately from the moving car and is destroyed on stage changes.
class FApexStage
{
  public:
    void Build(UWorld *World, const ApexEarth::LoadedTrackPackage &Package, const TSharedPtr<FJsonObject> &Meta);
    void Weather(int32 Mode, bool bVolumetric);
    bool Stream(bool bEnable, const ApexEarth::LoadedTrackPackage &Package, double TrimM, int32 Detail);
    void Update(const ApexEarth::Vec3 &Position, double TrimM, int32 Detail);
    FString StreamingStatus() const;
    void Clear();

  private:
    void StopStreaming();
    TWeakObjectPtr<AActor> TrackActor, LocalWorld;
    TWeakObjectPtr<UDirectionalLightComponent> Sun;
    TWeakObjectPtr<UExponentialHeightFogComponent> Fog;
    TWeakObjectPtr<USkyLightComponent> Sky;
    TArray<TWeakObjectPtr<UMaterialInstanceDynamic>> RoadSurfaces;
    TWeakObjectPtr<ACesium3DTileset> Tiles;
    TArray<TWeakObjectPtr<AActor>> Rings;
    bool bShowingTiles = false;
    double StreamStart = 0;
};
