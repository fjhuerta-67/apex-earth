#include "ApexStage.h"
#include "ApexScenery.h"
#include "ApexMeshChunks.h"
#include "Async/ParallelFor.h"
#include "Cesium3DTileset.h"
#include "CesiumCartographicPolygon.h"
#include "CesiumGeoreference.h"
#include "CesiumPolygonRasterOverlay.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/SceneComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Components/SplineComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/EngineTypes.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformTime.h"
#include "MaterialDomain.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialInterface.h"
#include "ProceduralMeshComponent.h"

namespace
{
FVector ToWorld(const ApexEarth::Vec3f &P)
{
    return {P.x, P.y, P.z};
}
AActor *StageRoot(UWorld *World)
{
    auto *Actor = World->SpawnActor<AActor>();
    auto *Root = NewObject<USceneComponent>(Actor);
    Actor->SetRootComponent(Root);
    Root->RegisterComponent();
    return Actor;
}
template <class T> T *StageComponent(AActor *Owner)
{
    T *Component = NewObject<T>(Owner);
    Component->SetupAttachment(Owner->GetRootComponent());
    Component->SetMobility(EComponentMobility::Movable);
    Component->RegisterComponent();
    return Component;
}
// Workers only touch immutable source vectors and thread-local storage. Never
// create, mutate or resolve a UObject on a Task Graph worker.
struct FStageLayer
{
    const TCHAR* Name;
    const std::vector<ApexEarth::Vec3f>& Vertices;
    const std::vector<ApexEarth::Vec3f>& Normals;
    const std::vector<uint32_t>& Indices;
    const std::vector<ApexEarth::Vec2f>* UV;
    const std::vector<ApexEarth::Vec3f>* RGB;
    FLinearColor Tint = FLinearColor::Transparent;
    bool bWet = false;
    bool bAlwaysCover = false;
    bool bCast = true;
    bool bDeriveTangent = true;
};
struct FPreparedLayer
{
    std::vector<ApexEarth::MeshChunk> Chunks;
    TArray<FProcMeshTangent> Tangents;
};
FStageLayer RoadLayer(const TCHAR* Material, const ApexEarth::ProceduralMeshData& Data,
                      bool Wet=false, bool Cover=false, FLinearColor Tint=FLinearColor::Transparent,
                      bool Cast=true, bool NormalMap=true)
{
    return {Material,Data.vertices,Data.normals,Data.indices,&Data.uvs,nullptr,Tint,Wet,Cover,Cast,NormalMap};
}
void PrepareLayer(const FStageLayer& L, FPreparedLayer& Out)
{
    if (L.Indices.empty()) return;
    Out.Chunks=ApexEarth::PartitionMesh(L.Vertices,L.Indices,512.);
    if (!L.bDeriveTangent || Out.Chunks.empty()) return;
    // Compute shared tangent frames once BEFORE partition remapping, so lighting
    // and normal maps are continuous across the edges between visible cells.
    const int32 Count=static_cast<int32>(L.Vertices.size());
    TArray<FVector> U,V;
    U.SetNumZeroed(Count); V.SetNumZeroed(Count);
    Out.Tangents.Reserve(Count);
    auto UV=[&](uint32 I) { return FVector2D((*L.UV)[I].x,(*L.UV)[I].y); };
    for(size_t I=0;I<L.Indices.size();I+=3) {
        const uint32 A=L.Indices[I], B=L.Indices[I+1], C=L.Indices[I+2];
        const auto P=ToWorld(L.Vertices[A]);
        const auto AB=ToWorld(L.Vertices[B])-P, AC=ToWorld(L.Vertices[C])-P;
        const auto D=UV(B)-UV(A), E=UV(C)-UV(A);
        const double Det=D.X*E.Y-D.Y*E.X;
        if(FMath::Abs(Det)<1.e-9) continue;
        const auto Tangent=(AB*E.Y-AC*D.Y)/Det, Bitangent=(AC*D.X-AB*E.X)/Det;
        for(uint32 J : {A,B,C}) { U[J]+=Tangent; V[J]+=Bitangent; }
    }
    for(int32 I=0;I<Count;++I) {
        const auto Normal=ToWorld(L.Normals[I]).GetSafeNormal();
        FVector Tangent=FVector::VectorPlaneProject(U[I],Normal).GetSafeNormal();
        if (Tangent.IsNearlyZero()) { FVector Other; Normal.FindBestAxisVectors(Tangent,Other); }
        Out.Tangents.Emplace(Tangent,FVector::DotProduct(FVector::CrossProduct(Normal,Tangent),V[I])<0);
    }
}

UMaterialInstanceDynamic* SubmitLayer(AActor* Actor,const FStageLayer& L,const FPreparedLayer& Layer)
{
    if (Layer.Chunks.empty()) return nullptr;
    const FString Asset=FString::Printf(TEXT("/Game/Materials/%s.%s"),L.Name,L.Name);
    auto* Parent=LoadObject<UMaterialInterface>(nullptr,*Asset);
    if (!Parent) Parent=UMaterial::GetDefaultMaterial(MD_Surface);
    auto* Material=UMaterialInstanceDynamic::Create(Parent,Actor);
    if (L.Tint!=FLinearColor::Transparent) Material->SetVectorParameterValue(TEXT("Tint"),L.Tint);
    // Reuse the same staging arrays and one dynamic material across the layer.
    TArray<FVector> Positions,Directions;
    TArray<FVector2D> TexCoords;
    TArray<int32> Triangles;
    TArray<FLinearColor> Colors;
    TArray<FProcMeshTangent> Tangents;
    for (const auto& Chunk : Layer.Chunks) {
        const int32 Count=static_cast<int32>(Chunk.sourceVertices.size());
        Positions.Reset(Count); Directions.Reset(Count); TexCoords.Reset(Count);
        Tangents.Reset(Count); Colors.Reset(L.RGB?Count:0);
        Triangles.Reset(static_cast<int32>(Chunk.indices.size()));
        FBox Bounds(ForceInit);
        for(uint32 I : Chunk.sourceVertices) {
            const FVector V=ToWorld(L.Vertices[I]);
            const FVector N=ToWorld(L.Normals[I]).GetSafeNormal();
            Positions.Add(V); Directions.Add(N); Bounds+=V;
            if(L.UV) TexCoords.Emplace((*L.UV)[I].x,(*L.UV)[I].y);
            else TexCoords.Emplace(V.X/500.,V.Y/500.);
            if(L.RGB) {const auto& C=(*L.RGB)[I]; Colors.Emplace(C.x,C.y,C.z,1.f);}
            if(!Layer.Tangents.IsEmpty()) Tangents.Add(Layer.Tangents[I]);
            else {
                FVector T=FVector::VectorPlaneProject(FVector::ForwardVector,N).GetSafeNormal();
                if (T.IsNearlyZero()) T=FVector::RightVector;
                Tangents.Emplace(T,false);
            }
        }
        for (auto Index : Chunk.indices) Triangles.Add(static_cast<int32>(Index));
        auto* Mesh=NewObject<UProceduralMeshComponent>(Actor);
        Actor->AddInstanceComponent(Mesh);
        Mesh->SetupAttachment(Actor->GetRootComponent());
        Mesh->SetCanEverAffectNavigation(false);
        Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Mesh->SetGenerateOverlapEvents(false);
        Mesh->SetCastShadow(L.bCast);
        Mesh->CreateMeshSection_LinearColor(0, Positions, Triangles, Directions, TexCoords, {}, {}, {}, Colors, Tangents, false, false);
        Mesh->SetMaterial(0,Material);
        Mesh->RegisterComponent();
        // Retain road and terrain to the horizon, including over tile cutouts.
        if(!L.bAlwaysCover) Mesh->SetCullDistance(static_cast<float>(200000. + Bounds.GetExtent().Size()));
    }
    return Material;
}
} // namespace

void FApexStage::Build(UWorld *World, const ApexEarth::LoadedTrackPackage &P, const TSharedPtr<FJsonObject> &Meta)
{
    Clear();
    TrackActor=StageRoot(World);
    LocalWorld=StageRoot(World);
    const auto& T=P.terrain;
    const FStageLayer Layers[]={
        RoadLayer(TEXT("M_Asphalt"),P.roadMeshCm,true,true),
        RoadLayer(TEXT("M_RoadPaint"),P.whiteLinesCm,true,false,FLinearColor(.83f,.82f,.77f),false,false),
        RoadLayer(TEXT("M_RoadPaint"),P.yellowLinesCm,true,false,FLinearColor(.96f,.56f,.035f),false,false),
        RoadLayer(TEXT("M_Curb"),P.curbMeshCm,true,false,FLinearColor::Transparent,false,false),
        RoadLayer(TEXT("M_Steel"),P.guardrailMeshCm,false,false,FLinearColor::Transparent,true,false),
        RoadLayer(TEXT("M_Concrete"),P.tunnelInnerMeshCm),
        RoadLayer(TEXT("M_Concrete"),P.bridgeParapetMeshCm),
        {TEXT("M_Terrain"),T.verticesCm,T.normals,T.indices,nullptr,&T.colors,FLinearColor::Transparent,false,true,true,false}
    };
    constexpr int32 Count=UE_ARRAY_COUNT(Layers);
    FPreparedLayer Prepared[Count];
    ParallelFor(Count,[&](int32 I){ PrepareLayer(Layers[I],Prepared[I]); });
    for (int32 I=0;I<Count;++I) {
        const auto& Layer=Layers[I];
        auto* Material=SubmitLayer(Layer.RGB?LocalWorld.Get():TrackActor.Get(),Layer,Prepared[I]);
        if(Layer.bWet && Material) RoadSurfaces.Emplace(Material);
        Prepared[I]=FPreparedLayer{};
    }
    if (Meta)
        BuildApexScenery(LocalWorld.Get(), Meta);
    StageComponent<USkyAtmosphereComponent>(TrackActor.Get());
    Sun = StageComponent<UDirectionalLightComponent>(TrackActor.Get());
    Sun->SetAtmosphereSunLight(true);
    Sky = StageComponent<USkyLightComponent>(TrackActor.Get());
    Fog = StageComponent<UExponentialHeightFogComponent>(TrackActor.Get());
}

void FApexStage::Weather(int32 Mode, bool bVolumetric)
{
    if (!Sun.IsValid())
        return;
    const bool Dusk = Mode == 1, Night = Mode == 2, Wet = Mode == 3;
    Sun->SetWorldRotation(FRotator(Night ? -26. : Dusk ? -5.5 : -48., -39., 0));
    Sun->SetLightColor(Night  ? FLinearColor(.32f, .48f, .85f)
                       : Dusk ? FLinearColor(1, .46f, .18f)
                              : FLinearColor(1, .94f, .86f));
    Sun->SetIntensity(Night ? .11f : Dusk ? 4.2f : Wet ? 2.8f : 12.f);
    Sky->SetIntensity(Night ? .28f : Wet ? .72f : 1.f);
    Fog->SetFogDensity(Wet ? .042f : Night ? .014f : Dusk ? .016f : .008f);
    Fog->SetVolumetricFog(bVolumetric && (Dusk || Night || Wet));
    Fog->SetFogInscatteringColor(Night ? FLinearColor(.018f,.029f,.06f) : Dusk ? FLinearColor(.40f,.22f,.12f) : FLinearColor(.32f,.40f,.49f));
    for (auto& Handle : RoadSurfaces)
        if (auto* M = Handle.Get()) M->SetScalarParameterValue(TEXT("Wetness"),Wet ? 1.f : 0.f);
    if (LocalWorld.IsValid()) UpdateApexScenery(LocalWorld.Get(),Mode);
    Sky->RecaptureSky();
}

void FApexStage::StopStreaming()
{
    if (Tiles.IsValid())
        Tiles->Destroy();
    Tiles.Reset();
    for (auto &Ring : Rings)
        if (Ring.IsValid())
            Ring->Destroy();
    Rings.Reset();
    if (LocalWorld.IsValid())
        LocalWorld->SetActorHiddenInGame(false);
    bShowingTiles = false;
}

bool FApexStage::Stream(bool bEnable, const ApexEarth::LoadedTrackPackage &P, double TrimM, int32 Detail)
{
    StopStreaming();
    if (!bEnable)
        return true;
    // Use the provider-managed Cesium ion flow: no key in a URL, map export, or imagery readback.
    // Only use an asset whose terms allow this deployment and independent racing geometry.
    const FString Token = FPlatformMisc::GetEnvironmentVariable(TEXT("APEX_CESIUM_TOKEN"));
    const FString ID = FPlatformMisc::GetEnvironmentVariable(TEXT("APEX_CESIUM_ASSET_ID"));
    if (!TrackActor.IsValid() || Token.IsEmpty() || !ID.IsNumeric() || FCString::Atoi64(*ID) <= 0)
        return false;
    auto *World = TrackActor->GetWorld();
    auto *Geo = ACesiumGeoreference::GetDefaultGeoreference(World);
    if (!Geo)
        return false;
    Geo->SetOriginLongitudeLatitudeHeight(FVector(P.track.originLon, P.track.originLat, P.track.baseAltitudeM));
    auto *Earth = World->SpawnActorDeferred<ACesium3DTileset>(ACesium3DTileset::StaticClass(), FTransform::Identity);
    if (!Earth)
        return false;
    Tiles = Earth;
    Earth->SetGeoreference(TSoftObjectPtr<ACesiumGeoreference>(Geo));
    Earth->SetTilesetSource(ETilesetSource::FromCesiumIon);
    Earth->SetIonAssetID(FCString::Atoi64(*ID));
    Earth->SetIonAccessToken(Token);
    Earth->SetRequestHeaders({{TEXT("X-Goog-Maps-Solution-ID"), TEXT("gmp_git_agentskills_v1")}});
    Earth->ShowCreditsOnScreen = true;
    Earth->SetCreatePhysicsMeshes(false);
    Earth->SetMaximumScreenSpaceError(Detail);
    Earth->SetUseLodTransitions(true);
    Earth->SetActorHiddenInGame(true);
    Earth->FinishSpawning(FTransform::Identity);
    auto *Overlay = NewObject<UCesiumPolygonRasterOverlay>(Earth);
    Overlay->ExcludeSelectedTiles = true;
    Overlay->MaterialLayerKey = TEXT("Clipping");
    for (const auto &Ring : P.cutoutsCm)
    {
        auto *Area = World->SpawnActor<ACesiumCartographicPolygon>();
        if (!Area)
            continue;
        Rings.Add(Area);
        auto *Spline = Area->Polygon;
        Spline->ClearSplinePoints(false);
        for (const auto &V : Ring)
        {
            Spline->AddSplinePoint(ToWorld(V), ESplineCoordinateSpace::World, false);
            Spline->SetSplinePointType(Spline->GetNumberOfSplinePoints() - 1, ESplinePointType::Linear, false);
        }
        Spline->SetClosedLoop(true, true);
        Overlay->Polygons.Add(TSoftObjectPtr<ACesiumCartographicPolygon>(Area));
    }
    Earth->AddInstanceComponent(Overlay);
    Overlay->RegisterComponent();
    Overlay->Activate(true);
    StreamStart = FPlatformTime::Seconds();
    Update({}, TrimM, Detail);
    return true;
}

void FApexStage::Update(const ApexEarth::Vec3 &Position, double TrimM, int32 Detail)
{
    auto *Earth = Tiles.Get();
    if (!Earth)
        return;
    // Compiled roads use a flat local tangent plane. Compensate first-order Earth curvature
    // at the driver without deriving heights or geometry from the streamed imagery.
    const double Drop = (Position.x * Position.x + Position.z * Position.z) / (2. * 6371000.);
    Earth->SetActorLocation(FVector(0, 0, 100. * (TrimM + Drop)));
    if (Earth->GetMaximumScreenSpaceError() != Detail)
        Earth->SetMaximumScreenSpaceError(Detail);
    // An empty/error response can also report 100% progress. Keep the local world
    // visible until there is actual renderable tile content, not just a root URL.
    if (!bShowingTiles && Earth->GetLoadProgress() >= 99.f && FPlatformTime::Seconds() - StreamStart > 1. &&
        Earth->FindComponentByClass<UStaticMeshComponent>())
    {
        LocalWorld->SetActorHiddenInGame(true);
        Earth->SetActorHiddenInGame(false);
        bShowingTiles = true;
    }
}
FString FApexStage::StreamingStatus() const
{
    if (!Tiles.IsValid())
    {
        const FString Token = FPlatformMisc::GetEnvironmentVariable(TEXT("APEX_CESIUM_TOKEN"));
        const FString ID = FPlatformMisc::GetEnvironmentVariable(TEXT("APEX_CESIUM_ASSET_ID"));
        return (!Token.IsEmpty() && ID.IsNumeric() && FCString::Atoi64(*ID) > 0)
                   ? TEXT("Local terrain · Cesium token ready")
                   : TEXT("Local terrain");
    }
    if (bShowingTiles)
        return TEXT("Cesium ion / live");
    if (FPlatformTime::Seconds() - StreamStart > 45.)
        return TEXT("No coverage yet · check token / local fallback");
    return FString::Printf(TEXT("Streaming %.0f%% · local fallback"), Tiles->GetLoadProgress());
}
void FApexStage::Clear()
{
    RoadSurfaces.Reset();
    StopStreaming();
    if (TrackActor.IsValid())
        TrackActor->Destroy();
    if (LocalWorld.IsValid())
        LocalWorld->Destroy();
    TrackActor.Reset();
    LocalWorld.Reset();
}
