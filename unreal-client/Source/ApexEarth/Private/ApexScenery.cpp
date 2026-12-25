#include "ApexScenery.h"

#include "Components/HierarchicalInstancedStaticMeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/MeshComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/StaticMesh.h"
#include "GameFramework/Actor.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialInterface.h"
#include "Misc/PackageName.h"
#include "ProceduralMeshComponent.h"
#include "UObject/UObjectGlobals.h"

#include <algorithm>
#include <cmath>
#include <vector>

namespace ApexScenery
{
// Work in local metres, in UE axis order. The compiler stores (east, up, south)
// and a right-handed rotation about up. Altitudes are already origin-relative.
using FValues = TArray<TSharedPtr<FJsonValue>>;
constexpr double Pi = 3.141592653589793;
const FVector Up(0, 0, 1);

bool Number(const FJsonObject& Obj, const TCHAR* Name, double& Out)
{
    return Obj.HasTypedField<EJson::Number>(Name) && Obj.TryGetNumberField(Name, Out) &&
           std::isfinite(Out) && std::abs(Out) <= 1000000.;
}

double Value(const FJsonObject& Obj, const TCHAR* Name, double Fallback = 0)
{
    double V;
    return Number(Obj, Name, V) ? V : Fallback;
}

bool Position(const FJsonObject& Obj, FVector& P)
{
    return Number(Obj, TEXT("x"), P.X) && Number(Obj, TEXT("z"), P.Y) && Number(Obj, TEXT("y"), P.Z);
}

bool Coordinate(const TSharedPtr<FJsonValue>& V, double& Out)
{
    return V && V->Type == EJson::Number && V->TryGetNumber(Out) && std::isfinite(Out) && std::abs(Out) <= 1000000.;
}

template <typename FVisit>
void Objects(const FJsonObject& Meta, const TCHAR* Name, FVisit Visit)
{
    const FValues* Entries = nullptr;
    if (!Meta.TryGetArrayField(Name, Entries)) return;
    for (const auto& Entry : *Entries)
    {
        const TSharedPtr<FJsonObject>* Obj = nullptr;
        if (Entry && Entry->TryGetObject(Obj) && Obj && Obj->IsValid()) Visit(**Obj);
    }
}

// Triangulate rings without assuming a particular winding. Between consecutive
// vertex ordinates each boundary edge is linear, and alternating crossings are
// the exact filled intervals. No fans across concavities or island cutouts.
struct FPoint { double X, Y; };
using FRing = std::vector<FPoint>;
struct FStrip { double Y0, Y1, L0, L1, R0, R1; };

double Area(const FRing& Ring)
{
    double Twice = 0;
    FPoint A = Ring.back();
    for (FPoint B : Ring)
    {
        Twice += A.X * B.Y - A.Y * B.X;
        A = B;
    }
    return Twice * .5;
}

bool Tessellate(const std::vector<FRing>& Rings, std::vector<FStrip>& Strips)
{
    struct FCrossing { double X0, X1; };
    std::vector<double> Levels;
    double Target = 0;
    for (const FRing& Ring : Rings)
    {
        if (Ring.size() < 3 || Levels.size() + Ring.size() > 8192) return false;
        const double Size = std::abs(Area(Ring));
        if (Size < .001) return false;
        Target += Levels.empty() ? Size : -Size;
        for (FPoint P : Ring) Levels.push_back(P.Y);
    }
    if (Target <= 0) return false;
    std::sort(Levels.begin(), Levels.end());
    Levels.erase(std::unique(Levels.begin(), Levels.end()), Levels.end());
    std::vector<FCrossing> Cuts;
    double Filled = 0;
    for (size_t I = 1; I < Levels.size(); ++I)
    {
        const double Y0 = Levels[I - 1], Y1 = Levels[I];
        Cuts.clear();
        for (const FRing& Ring : Rings)
        {
            FPoint A = Ring.back();
            for (FPoint B : Ring)
            {
                if (std::min(A.Y, B.Y) <= Y0 && std::max(A.Y, B.Y) >= Y1)
                {
                    const double Slope = (B.X - A.X) / (B.Y - A.Y);
                    Cuts.push_back({A.X + (Y0 - A.Y) * Slope, A.X + (Y1 - A.Y) * Slope});
                }
                A = B;
            }
        }
        if (Cuts.size() % 2) return false;
        std::sort(Cuts.begin(), Cuts.end(), [](FCrossing A, FCrossing B) { return A.X0 + A.X1 < B.X0 + B.X1; });
        for (size_t J = 0; J < Cuts.size(); ++J)
        {
            if (J && (Cuts[J].X0 < Cuts[J-1].X0 - 1e-6 || Cuts[J].X1 < Cuts[J-1].X1 - 1e-6)) return false;
            if (J % 2 == 0) continue;
            const FCrossing L = Cuts[J-1], R = Cuts[J];
            if (Strips.size() >= 100000) return false;
            Strips.push_back({Y0, Y1, L.X0, L.X1, R.X0, R.X1});
            Filled += (Y1 - Y0) * (R.X0 - L.X0 + R.X1 - L.X1) * .5;
        }
    }
    // Reject malformed contours, including islands outside the shoreline.
    return std::abs(Filled - Target) <= std::max(.0001, Target * 1e-8);
}

bool ReadRing(const FValues& Points, FRing& Ring)
{
    if (Points.Num() < 3 || Points.Num() > 8192) return false;
    Ring.reserve(Points.Num());
    for (const auto& V : Points)
    {
        const FValues* Pair = nullptr;
        FPoint P;
        if (!V || !V->TryGetArray(Pair) || Pair->Num() != 2 ||
            !Coordinate((*Pair)[0], P.X) || !Coordinate((*Pair)[1], P.Y)) return false;
        Ring.push_back(P);
    }
    return true;
}

// Low 24 bits are sRGB, high byte selects a shared material template.
constexpr uint32 Steel = 0x01000000, Concrete = 0x02000000, Lamp = 0x03000000;
constexpr uint32 Slate = 0x535963, Glass = Steel | 0x47647a, Trim = Steel | 0x81909a;
constexpr uint32 Warm = Lamp | 0xffdf9b, Gloss = 0x04000000, Asphalt = 0x05393d43;
constexpr uint32 Ocean = Gloss | 0x185e70, Lake = Gloss | 0x307372, River = Gloss | 0x436a6c;
constexpr uint32 HomeLight = Lamp | 0xffca90, OfficeLight = Lamp | 0xdce7ed, Signal = Lamp | 0x34ce79;
constexpr uint32 Stone = Concrete | 0xdecbb3;
constexpr int32 HierarchyThreshold = 96;

enum EShape { Box, Cylinder, Cone, Ball, ShapeCount };
enum ERange { Skyline, Forest, Street, Detail };

struct FSurface
{
    TArray<FVector> Vertices, Normals;
    TArray<int32> Indices;
    TArray<FVector2D> UV;
    TArray<FProcMeshTangent> Tangents;

    void Triangle(FVector A, FVector B, FVector C, FVector Outside)
    {
        // UE front faces use the reverse edge cross. Ignore collapsed ends of
        // trapezoids and compute the real grade normal for cross-streets.
        FVector N = FVector::CrossProduct(C - A, B - A);
        if (N.SizeSquared() < 1e-16) return;
        if (FVector::DotProduct(N, Outside) < 0)
        {
            std::swap(B, C);
            N = -N;
        }
        N = N.GetSafeNormal(1e-18);
        // Anchor UVs to the stage, not to a triangle's diagonal. Both halves of
        // each concrete facade must share the same tangent and texture origin.
        const FVector Axis = std::abs(N.Z) > .9 ? FVector(0, 1, 0) : Up;
        const FVector T = FVector::CrossProduct(Axis, N).GetSafeNormal();
        const FVector Bitangent = FVector::CrossProduct(N, T);
        for (const FVector& P : {A, B, C})
        {
            Indices.Add(Vertices.Add(P * 100.));
            Normals.Add(N);
            Tangents.Emplace(T, false);
            UV.Emplace(FVector::DotProduct(P, T) * .25, FVector::DotProduct(P, Bitangent) * .25);
        }
    }

    void Quad(FVector A, FVector B, FVector C, FVector D, FVector Outside)
    {
        Triangle(A, B, C, Outside);
        Triangle(A, C, D, Outside);
    }

    void WaterStrip(const FStrip& S, double Z, double Amplitude)
    {
        // Keep the shoreline and altitude exact. A pair of crossing swells
        // perturbs reflections through normals only. Bake once, not on tick.
        auto Vertex = [&](double X, double Y)
        {
            const double A = Amplitude * std::sin(.051 * X + .12 * Y);
            const double B = Amplitude * .52 * std::sin(.21 * X - .074 * Y);
            const double Dx = .42 * A + B;
            Vertices.Emplace(X * 100., Y * 100., Z * 100.);
            Normals.Add(FVector(Dx, A - .35 * B, 1).GetSafeNormal());
            Tangents.Emplace(FVector(1, 0, -Dx).GetSafeNormal(), false);
            UV.Emplace(X * .04, Y * .04);
        };
        const double W0 = S.R0 - S.L0, W1 = S.R1 - S.L1;
        // Share vertices across the strip and limit refinement of horizon-sized spans.
        const int32 Steps = std::clamp(1 + int32(std::max(W0, W1) / 32.), 1, 5);
        for (int32 I = 0; I <= Steps; ++I)
        {
            const double T = double(I) / Steps;
            const int32 Index = Vertices.Num();
            Vertex(S.L0 + W0 * T, S.Y0);
            Vertex(S.L1 + W1 * T, S.Y1);
            if (!I) continue;
            if (W1 > 1e-7)
            {
                Indices.Add(Index - 2);
                Indices.Add(Index - 1);
                Indices.Add(Index + 1);
            }
            if (W0 > 1e-7)
            {
                Indices.Add(Index - 2);
                Indices.Add(Index + 1);
                Indices.Add(Index);
            }
        }
    }
};

// One tag on one component per shared weather-sensitive MID. All references
// stay with the owning stage; changing stages needs no global cache cleanup.
struct FWeatherSlot
{
    uint32 Finish;
    FName Tag;
};

const FWeatherSlot WeatherSlots[] = {
    {Warm, TEXT("Apex.Scenery.Lamps")}, {HomeLight, TEXT("Apex.Scenery.Homes")},
    {OfficeLight, TEXT("Apex.Scenery.Offices")}, {Asphalt, TEXT("Apex.Scenery.Pavement")},
    {Ocean, TEXT("Apex.Scenery.Sea")}, {Lake, TEXT("Apex.Scenery.Lake")}, {River, TEXT("Apex.Scenery.River")}};

FLinearColor LinearTint(uint32 Finish)
{
    const FColor RGB(uint8(Finish >> 16), uint8(Finish >> 8), uint8(Finish), 255);
    return FLinearColor::FromSRGBColor(RGB);
}

void SetWeather(UMaterialInstanceDynamic* MID, uint32 Finish, int32 Mode)
{
    const bool Dusk = Mode == 1, Night = Mode == 2, Wet = Mode == 3;
    if (Finish == Asphalt)
    {
        MID->SetScalarParameterValue(TEXT("Wetness"), Wet ? 1.f : 0.f);
        return;
    }
    if (Finish == Warm || Finish == HomeLight || Finish == OfficeLight)
    {
        const bool Pole = Finish == Warm;
        const uint32 DayTint = Pole ? 0xe3e1d8 : Glass;
        // Occupied panes look like the unlit glass by day. Lumen sees a few
        // moderately bright emitters rather than a point light at every pole.
        MID->SetVectorParameterValue(TEXT("Tint"), LinearTint(Dusk || Night ? Finish : DayTint));
        const float Glow = Pole ? (Night ? 1.85f : .82f) : (Night ? .46f : .21f);
        MID->SetScalarParameterValue(TEXT("Glow"), Dusk || Night ? Glow : 0.f);
        return;
    }
    // Reflected sky and the gloss material provide the highlights. Keep the
    // underlying water diffuse color dark in moonlight and desaturate in rain.
    FLinearColor Tint = LinearTint(Finish);
    if (Night) Tint = Tint * FLinearColor(.34f, .41f, .56f);
    else if (Dusk) Tint = Tint * FLinearColor(1.2f, .76f, .73f);
    else if (Wet) Tint = Tint * FLinearColor(1.1f, .68f, .72f);
    MID->SetVectorParameterValue(TEXT("Tint"), Tint);
}

struct FScene
{
    // One instanced component per (mesh, finish, distance class).
    TMap<uint64, TArray<FTransform>> Instances;
    TMap<uint32, FSurface> Surfaces;

    void Place(EShape Shape, uint32 Finish, FVector P, FVector Size, FQuat Q, ERange Range)
    {
        const uint64 Key = (uint64(Range) << 40) | (uint64(Shape) << 32) | Finish;
        Instances.FindOrAdd(Key).Emplace(Q, P * 100., Size);
    }

    void Commit(AActor* Owner)
    {
        UStaticMesh* Meshes[ShapeCount] = {
            LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")),
            LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cylinder.Cylinder")),
            LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cone.Cone")),
            LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Sphere.Sphere"))};
        auto Generated = [](const TCHAR* Name) -> UMaterialInterface*
        {
            const FString Package = FString(TEXT("/Game/Materials")) / Name;
            if (!FPackageName::DoesPackageExist(Package)) return nullptr;
            return LoadObject<UMaterialInterface>(nullptr, *(Package + TEXT(".") + Name));
        };
        UMaterialInterface* Bases[] = {
            Generated(TEXT("M_Solid")), Generated(TEXT("M_Steel")), Generated(TEXT("M_Concrete")),
            Generated(TEXT("M_Lamp")), Generated(TEXT("M_Paint")), Generated(TEXT("M_Asphalt"))};
        UMaterialInterface* Basic = Bases[0] ? nullptr : LoadObject<UMaterialInterface>(
            nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
        TMap<uint32, UMaterialInterface*> Materials;
        auto Init = [&](UMeshComponent* Component, uint32 Finish)
        {
            Owner->AddInstanceComponent(Component);
            Component->SetupAttachment(Owner->GetRootComponent());
            Component->SetMobility(EComponentMobility::Movable);
            Component->SetCanEverAffectNavigation(false);
            Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            Component->SetGenerateOverlapEvents(false);
            UMaterialInterface*& Material = Materials.FindOrAdd(Finish);
            if (!Material)
            {
                UMaterialInterface* Base = Bases[Finish >> 24];
                if (!Base) Base = Bases[0] ? Bases[0] : Basic;
                if (!Base) return;
                auto* MID = UMaterialInstanceDynamic::Create(Base, Owner);
                if (!MID) return;
                if (Base != Bases[5])
                    MID->SetVectorParameterValue(Base == Basic ? TEXT("Color") : TEXT("Tint"), LinearTint(Finish));
                if (Base == Bases[3] && Finish == Signal) MID->SetScalarParameterValue(TEXT("Glow"), .72f);
                if (Base == Bases[Finish >> 24])
                {
                    for (const FWeatherSlot& Slot : WeatherSlots)
                    {
                        if (Slot.Finish != Finish) continue;
                        Component->ComponentTags.Add(Slot.Tag);
                        SetWeather(MID, Finish, 0);
                        break;
                    }
                }
                Material = MID;
            }
            Component->SetMaterial(0, Material);
        };
        constexpr int32 CullCm[] = {360000, 145000, 75000, 35000};
        for (auto& Batch : Instances)
        {
            UStaticMesh* Mesh = Meshes[(Batch.Key >> 32) & 255];
            if (!Mesh) continue;
            const uint32 Range = uint32(Batch.Key >> 40);
            // Small batches (mostly individual landmark finishes) do not need
            // a cluster tree. Large, dispersed groups retain hierarchical culling.
            UInstancedStaticMeshComponent* Component = nullptr;
            if (Batch.Value.Num() >= HierarchyThreshold)
                Component = NewObject<UHierarchicalInstancedStaticMeshComponent>(Owner);
            else
                Component = NewObject<UInstancedStaticMeshComponent>(Owner);
            Component->SetStaticMesh(Mesh);
            const uint32 Finish = uint32(Batch.Key);
            Init(Component, Finish);
            Component->SetCastShadow(Range != Detail && Finish != Glass && (Finish >> 24) != (Lamp >> 24));
            Component->SetCullDistances(CullCm[Range] * 4 / 5, CullCm[Range]);
            // Normalize pivots and extents, including non-unit cone/cylinder assets.
            const FBox Bounds = Mesh->GetBoundingBox();
            const FVector Unit = FVector(100., 100., 100.) / Bounds.GetSize();
            const FVector Pivot = Bounds.GetCenter();
            const bool OffCentre = Pivot.SizeSquared() > 1e-8;
            if (OffCentre || (Unit - FVector(1, 1, 1)).SizeSquared() > 1e-12)
            {
                for (FTransform& Transform : Batch.Value)
                {
                    const FVector Scale = Transform.GetScale3D() * Unit;
                    Transform.SetScale3D(Scale);
                    if (OffCentre) Transform.AddToTranslation(-Transform.GetRotation().RotateVector(Pivot * Scale));
                }
            }
            Component->RegisterComponent();
            // One bulk insertion per batch. Let the HISM's normal AddInstances
            // path schedule its tree once; do not force an extra synchronous build.
            Component->PreAllocateInstancesMemory(Batch.Value.Num());
            Component->AddInstances(Batch.Value, false, false, false);
        }
        for (auto& Batch : Surfaces)
        {
            const FSurface& S = Batch.Value;
            if (S.Indices.IsEmpty()) continue;
            auto* Component = NewObject<UProceduralMeshComponent>(Owner);
            Init(Component, Batch.Key);
            Component->SetCastShadow(Batch.Key != Ocean && Batch.Key != Lake && Batch.Key != River && Batch.Key != Asphalt);
            Component->CreateMeshSection_LinearColor(0, S.Vertices, S.Indices, S.Normals, S.UV, {}, {}, {}, {}, S.Tangents, false, false);
            Component->RegisterComponent();
        }
    }
};

struct FPlacement
{
    FScene& Scene;
    FVector Origin;
    FQuat Rotation;
    double Scale = 1.;
    ERange Range = Skyline;

    FVector Point(FVector Offset) const { return Origin + Rotation.RotateVector(Offset * Scale); }

    void Part(EShape Shape, uint32 Finish, FVector Offset, FVector Size, FQuat Tilt = FQuat::Identity) const
    {
        Scene.Place(Shape, Finish, Point(Offset), Size * Scale, Rotation * Tilt, Range);
    }

    void Beam(uint32 Finish, FVector A, FVector B, double Width) const
    {
        const FVector Delta = B - A;
        if (Delta.SizeSquared() < 1e-6) return;
        Part(Box, Finish, (A + B) * .5, {Width, Width, Delta.Size()}, FQuat::FindBetweenNormals(Up, Delta.GetSafeNormal()));
    }
};

uint32 WallFinish(const FJsonObject& Building)
{
    FString Hex;
    // M_Concrete and M_Steel consume a uniform Tint, not per-instance data.
    // Match the OSM color to a bounded material set, including the gable ends
    // and polygon walls. Arbitrary hex colors can no longer create new batches.
    const bool Tower = Value(Building, TEXT("k")) == 2;
    if (!Building.TryGetStringField(TEXT("c"), Hex) || Hex.Len() != 7 || Hex[0] != '#')
        return Tower ? Glass : Stone;
    const FColor C = FColor::FromHex(Hex);
    constexpr uint32 Facades[] = {Stone, Concrete | 0xf1eae0, Concrete | 0xcad0d5, Concrete | 0x9da6af,
                                  Concrete | 0xb67b5c, Steel | 0x819fb7, Steel | 0x59768c};
    int32 Best = 1000000;
    uint32 Finish = Stone;
    for (uint32 Candidate : Facades)
    {
        if (((Candidate >> 24) == (Steel >> 24)) != Tower) continue;
        const int32 R = C.R - uint8(Candidate >> 16), G = C.G - uint8(Candidate >> 8), B = C.B - uint8(Candidate);
        const int32 Distance = 2 * R * R + 3 * G * G + B * B;
        if (Distance < Best)
        {
            Best = Distance;
            Finish = Candidate;
        }
    }
    return Finish;
}

// Position-based variation keeps occupied rooms stable across weather changes,
// track reloads and different enumeration orders of the source tiles.
uint32 RoomPattern(FVector P)
{
    const uint32 X = uint32(int32(P.X * 10.)), Y = uint32(int32(P.Y * 10.)), Z = uint32(int32(P.Z * 10.));
    const uint32 ValueAtRoom = (X * 73856093u) ^ (Y * 19349663u) ^ (Z * 83492791u);
    return ValueAtRoom ^ (ValueAtRoom >> 16);
}

void OccupiedPane(FScene& Scene, FVector Centre, FQuat Yaw, double Width, int32 Bays, bool Office)
{
    // Never illuminate an entire ribbon window. At most one bay per face
    // and floor; place glazing slightly proud of the dark strip, inside the ribs.
    const uint32 Pattern = RoomPattern(Centre);
    if (Pattern % 100 >= (Office ? 37u : 28u)) return;
    const int32 Bay = int32((Pattern / 100) % uint32(Bays));
    const double Offset = Width * ((Bay + .5) / Bays - .5);
    const double PaneWidth = std::min(2.6, Width / Bays * .66);
    Scene.Place(Box, Office ? OfficeLight : HomeLight, Centre + Yaw.RotateVector({Offset, 0, 0}),
                {PaneWidth, .25, Office ? 1.93 : 1.48}, Yaw, Street);
}

void Building(FScene& Scene, const FJsonObject& Obj)
{
    FVector P;
    const double W = Value(Obj, TEXT("w")), D = Value(Obj, TEXT("d")), H = Value(Obj, TEXT("h"));
    if (!Position(Obj, P) || W < 1 || D < 1 || H < 1 || W > 500 || D > 500 || H > 1000) return;
    const int32 Kind = int32(Value(Obj, TEXT("k")));
    const uint32 Wall = WallFinish(Obj);
    FPlacement B{Scene, P, FQuat(Up, -Value(Obj, TEXT("yaw")))};
    constexpr double Drop = 2.4;
    B.Part(Box, Wall, {0, 0, (H - Drop) * .5}, {W, D, H + Drop});
    if (Kind == 0)
    {
        // Ridge parallel to the long axis of the compiler's oriented rectangle.
        constexpr uint32 Tiles[] = {0xa04e38, 0x754738, Slate};
        const uint32 Roof = Tiles[RoomPattern(P) % 3];
        const double Rise = std::clamp(.25 * D, 1.35, 3.6), Run = D * .5 + .35;
        const double Slope = std::atan2(Rise, Run);
        for (double Side : {-1., 1.})
        {
            B.Part(Box, Roof, {0, Side * Run * .5, H - .12 + Rise * .5},
                   {W + .62, std::hypot(Run, Rise) + .10, .17}, FQuat(FVector(1, 0, 0), -Side * Slope));
            const double X = Side * W * .5;
            Scene.Surfaces.FindOrAdd(Wall).Triangle(B.Point({X, -D * .5, H}), B.Point({X, D * .5, H}),
                B.Point({X, 0, H + Rise - .12}), B.Rotation.RotateVector({Side, 0, 0}));
        }
        B.Range = Detail;
        B.Part(Box, Slate, {0, D * .5, 1.3}, {1.15, .14, 2.65});
        const int32 Floors = std::clamp(int32(H / 2.8), 1, 3);
        for (int32 I = 0; I < Floors; ++I)
        {
            for (double Side : {-1., 1.})
            {
                for (double End : {-1., 1.})
                {
                    const FVector Pane(End * W * .29, Side * D * .5, (I + .57) * H / Floors);
                    const uint32 Finish = RoomPattern(B.Point(Pane)) % 100 < 29 ? HomeLight : Glass;
                    B.Part(Box, Finish, Pane, {std::min(2.1, W * .22), .12, 1.45});
                }
            }
        }
        return;
    }
    B.Part(Box, Slate, {0, 0, H + .08}, {W + .24, D + .24, .22});
    const double PlantH = std::clamp(.10 * H, 1., 3.);
    B.Part(Box, Trim, {W * .10, 0, H + .18 + PlantH * .5}, {W * .34, D * .42, PlantH});
    B.Range = Street;
    if (Kind == 3)
    {
        // Warehouse loading bays and high clerestory glazing.
        const int32 Bays = std::clamp(int32(W / 8.), 1, 6);
        for (int32 I = 0; I < Bays; ++I)
            B.Part(Box, Slate, {W * ((I + .5) / Bays - .5), D * .5, 1.8}, {3.55, .21, 3.8});
        for (double Side : {-1., 1.})
            B.Part(Box, Glass, {Side * W * .5, 0, H - 1.25}, {.14, D * .87, 1.});
    }
    else
    {
        // Through-slabs border both opposing glazed faces with one instance.
        const int32 FrontBays = std::clamp(int32(W / 4.5), 2, 12);
        const int32 SideBays = std::clamp(int32(D / 4.5), 2, 8);
        const uint32 Rib = Kind == 2 ? Trim : (Concrete | 0xe1dacf);
        const double Thickness = Kind == 2 ? .13 : .44;
        B.Range = Detail;
        for (int32 I = 1; I < FrontBays; ++I)
            B.Part(Box, Rib, {W * (double(I) / FrontBays - .5), 0, H * .5}, {Thickness, D + .18, H});
        for (int32 I = 1; I < SideBays; ++I)
            B.Part(Box, Rib, {0, D * (double(I) / SideBays - .5), H * .5}, {W + .18, Thickness, H});
        B.Range = Street;
        const int32 Floors = std::clamp(int32(H / 3.4), 1, 36);
        const FQuat SideYaw = B.Rotation * FQuat(Up, Pi * .5);
        for (int32 I = 0; I < Floors; ++I)
        {
            const double Height = (I + .55) * H / Floors;
            if (Kind == 2)
            {
                // A single shallow slab reveals a mullion around all four sides.
                B.Part(Box, Trim, {0, 0, I * H / Floors + .2}, {W + .21, D + .21, .24});
            }
            for (double Side : {-1., 1.})
            {
                const FVector Front(0, Side * D * .5, Height), End(Side * W * .5, 0, Height);
                if (Kind != 2)
                {
                    B.Part(Box, Glass, Front, {W * .92, .15, 1.62});
                    B.Part(Box, Glass, End, {.15, D * .92, 1.62});
                }
                OccupiedPane(Scene, B.Point(Front), B.Rotation, W, FrontBays, Kind == 2);
                OccupiedPane(Scene, B.Point(End), SideYaw, D, SideBays, Kind == 2);
            }
        }
    }
}

void Polygon(FScene& Scene, const FJsonObject& Obj, double Base, uint32 Top, double Height = 0.)
{
    const FValues* Outer = nullptr;
    if (!Obj.TryGetArrayField(TEXT("outer"), Outer)) return;
    std::vector<FRing> Rings(1);
    if (!ReadRing(*Outer, Rings.front())) return;
    if (Obj.HasField(TEXT("holes")))
    {
        const FValues* Holes = nullptr;
        if (!Obj.TryGetArrayField(TEXT("holes"), Holes)) return;
        size_t Vertices = Rings.front().size();
        for (const auto& Hole : *Holes)
        {
            const FValues* Points = nullptr;
            if (!Hole || !Hole->TryGetArray(Points) || !ReadRing(*Points, Rings.emplace_back())) return;
            Vertices += Rings.back().size();
            if (Vertices > 8192) return;
        }
    }
    std::vector<FStrip> Strips;
    if (!Tessellate(Rings, Strips)) return;
    const double Z = Base + Height;
    FSurface& Cap = Scene.Surfaces.FindOrAdd(Top);
    if (Height == 0.)
    {
        for (const FStrip& S : Strips) Cap.WaterStrip(S, Z, Top == Ocean ? .033 : .017);
        return;
    }
    for (const FStrip& S : Strips)
        Cap.Quad({S.L0, S.Y0, Z}, {S.R0, S.Y0, Z}, {S.R1, S.Y1, Z}, {S.L1, S.Y1, Z}, Up);
    FSurface& Walls = Scene.Surfaces.FindOrAdd(WallFinish(Obj));
    const int32 Kind = int32(Value(Obj, TEXT("k")));
    const int32 Floors = std::clamp(int32(Height / 3.4), 1, 36);
    for (const FRing& Ring : Rings)
    {
        const bool Positive = (Area(Ring) > 0) == (&Ring == &Rings.front());
        FPoint A = Ring.back();
        for (FPoint B : Ring)
        {
            const FVector Normal(B.Y - A.Y, A.X - B.X, 0);
            Walls.Quad({A.X, A.Y, Base - 2.4}, {B.X, B.Y, Base - 2.4}, {B.X, B.Y, Z}, {A.X, A.Y, Z},
                       Positive ? Normal : -Normal);
            // Narrow bands follow individual facade edges rather than crossing
            // the courtyards and recesses of a concave footprint.
            const double Length = Normal.Size();
            if (Length > 3.5 && (Kind == 1 || Kind == 2))
            {
                const FQuat Yaw(Up, std::atan2(B.Y - A.Y, B.X - A.X));
                for (int32 I = 0; I < Floors; ++I)
                {
                    const double Floor = Base + I * Height / Floors;
                    const FVector Centre((A.X + B.X) * .5, (A.Y + B.Y) * .5, Floor + .55 * Height / Floors);
                    const FVector Band(Centre.X, Centre.Y, Kind == 2 ? Floor + .2 : Centre.Z);
                    Scene.Place(Box, Kind == 2 ? Trim : Glass, Band, {Length - .85, .18, Kind == 2 ? .24 : 1.62},
                                Yaw, Street);
                    OccupiedPane(Scene, Centre, Yaw, Length - .85, std::max(1, int32(Length / 4.5)), Kind == 2);
                }
            }
            A = B;
        }
    }
}

void Water(FScene& Scene, const FJsonObject& Meta)
{
    const TSharedPtr<FJsonObject>* Data = nullptr;
    if (!Meta.TryGetObjectField(TEXT("water"), Data) || !Data || !Data->IsValid()) return;
    const FJsonObject& W = **Data;
    bool HasOcean = false;
    double Level;
    // Never infer an ocean from base altitude, and never substitute a giant plane.
    if (W.HasTypedField<EJson::Boolean>(TEXT("hasOcean")) && W.TryGetBoolField(TEXT("hasOcean"), HasOcean) &&
        HasOcean && Number(W, TEXT("oceanLevelY"), Level))
        Objects(W, TEXT("oceanPolys"), [&](const FJsonObject& Poly) { Polygon(Scene, Poly, Level, Ocean); });
    Objects(W, TEXT("inlandPolys"), [&](const FJsonObject& Poly)
    {
        bool IsRiver = false;
        Poly.TryGetBoolField(TEXT("isRiver"), IsRiver);
        if (Number(Poly, TEXT("y"), Level)) Polygon(Scene, Poly, Level, IsRiver ? River : Lake);
    });
}

void Tree(FScene& Scene, const FJsonObject& Obj)
{
    FVector P;
    if (!Position(Obj, P)) return;
    const double Size = std::clamp(Value(Obj, TEXT("s"), 1.), .2, 4.);
    const int32 Kind = int32(Value(Obj, TEXT("kind"), Value(Obj, TEXT("pine"))));
    const double Phase = std::fmod(P.X * .19 + P.Y * .47, 2 * Pi);
    FPlacement T{Scene, P, FQuat(Up, Phase), Size, Forest};
    constexpr uint32 Bark = 0x614933;
    if (Kind == 2)
    {
        T.Part(Cylinder, Bark, {0, 0, 3.85}, {.36, .36, 9.1});
        T.Part(Ball, 0x405f33, {0, 0, 8.25}, {1.2, 1.2, 1.55});
        // Flattened tapered leaves replace eight full sphere meshes per palm.
        // All leaves share two batches regardless of palm count or orientation.
        for (int32 I = 0; I < 6; ++I)
        {
            const FQuat Turn(Up, I * Pi / 3.);
            const double Tilt = I % 2 ? .31 : -.17;
            T.Part(Cone, I % 2 ? 0x557b38 : 0x789149, Turn.RotateVector({1.48, 0, 8.38 - 1.48 * Tilt}),
                   {.36, 1.32, 3.32}, Turn * FQuat(FVector(0, 1, 0), Pi * .5 + Tilt));
        }
    }
    else if (Kind == 1)
    {
        T.Part(Cylinder, Bark, {0, 0, 1.45}, {.39, .39, 4.4});
        T.Part(Cone, 0x254837, {0, 0, 3.45}, {4.25, 4.25, 4.45});
        T.Part(Cone, 0x2e5842, {0, 0, 5.25}, {3.45, 3.45, 4.60});
        T.Part(Cone, 0x416949, {0, 0, 6.96}, {2.45, 2.45, 4.75});
    }
    else
    {
        T.Part(Cylinder, Bark, {0, 0, 1.6}, {.52, .52, 4.6});
        T.Part(Ball, 0x405f33, {0, 0, 4.4}, {5.3, 4.6, 4.1});
        T.Part(Ball, 0x678441, {-.74, .25, 5.84}, {3.9, 3.75, 3.55});
        if (Phase > 0) T.Part(Ball, 0x405f33, {1.3, -.55, 5.15}, {3.36, 3.25, 3.15});
    }
}

void CrossRoad(FScene& Scene, const FJsonObject& Obj)
{
    const double HalfWidth = Value(Obj, TEXT("w")) * .5;
    const FValues* Raw = nullptr;
    if (HalfWidth <= 0 || HalfWidth > 40 || !Obj.TryGetArrayField(TEXT("pts"), Raw)) return;
    TArray<FVector> Points;
    for (const auto& Entry : *Raw)
    {
        const FValues* Triple = nullptr;
        FVector P;
        if (!Entry || !Entry->TryGetArray(Triple) || Triple->Num() != 3 || !Coordinate((*Triple)[0], P.X) ||
            !Coordinate((*Triple)[1], P.Z) || !Coordinate((*Triple)[2], P.Y)) return;
        if (Points.IsEmpty() || (P - Points.Last()).SizeSquared2D() > .0001) Points.Add(P);
    }
    if (Points.Num() < 2) return;
    // The compiler has already lowered each crossing below the race surface.
    FSurface& Deck = Scene.Surfaces.FindOrAdd(Asphalt);
    FVector LastOffset = FVector::ZeroVector;
    for (int32 I = 0; I < Points.Num(); ++I)
    {
        const FVector Prev = Points[std::max(0, I - 1)], Next = Points[std::min(Points.Num() - 1, I + 1)];
        const FVector Offset = FVector::CrossProduct(Up, Next - Prev).GetSafeNormal() * HalfWidth;
        if (I) Deck.Quad(Prev - LastOffset, Prev + LastOffset, Points[I] + Offset, Points[I] - Offset, Up);
        LastOffset = Offset;
    }
}

void StreetLight(FScene& Scene, const FJsonObject& Obj)
{
    FVector P;
    if (!Position(Obj, P)) return;
    // Local +X points toward the carriageway from the right shoulder.
    const double Yaw = -Value(Obj, TEXT("yaw")) + (Value(Obj, TEXT("side")) < 0 ? Pi : 0.);
    const FPlacement L{Scene, P, FQuat(Up, Yaw), 1., Street};
    L.Part(Cylinder, Trim, {0, 0, 3.13}, {.15, .15, 7.});
    L.Part(Cylinder, Slate, {0, 0, .25}, {.28, .28, .89});
    L.Beam(Trim, {0, 0, 6.54}, {.7, 0, 6.95}, .13);
    L.Part(Box, Trim, {1.24, 0, 6.93}, {1.2, .11, .11});
    L.Part(Box, Slate, {1.88, 0, 6.9}, {.84, .37, .17});
    L.Part(Box, Warm, {1.88, 0, 6.8}, {.73, .28, .07});
}

void Intersection(FScene& Scene, const FJsonObject& Obj)
{
    FVector P;
    const double Width = Value(Obj, TEXT("hw"));
    if (!Position(Obj, P) || Width <= 0 || Width > 50) return;
    // A static green phase faces the route. This is scenery, not traffic logic.
    const FPlacement L{Scene, P, FQuat(Up, -Value(Obj, TEXT("yaw"))), 1., Street};
    const double Post = Width + 1.25;
    L.Part(Cylinder, Trim, {Post, 0, 2.95}, {.29, .29, 6.4});
    L.Beam(Trim, {Post, 0, 6}, {-Width * .65, 0, 6}, .21);
    for (double X : {-Width * .45, Width * .45})
    {
        L.Part(Box, 0x1d2328, {X, 0, 5.43}, {.51, .35, 1.21});
        L.Part(Ball, 0x582321, {X, -.18, 5.79}, {.28, .08, .28});
        L.Part(Ball, 0x584117, {X, -.18, 5.43}, {.28, .08, .28});
        L.Part(Ball, Signal, {X, -.18, 5.07}, {.28, .08, .28});
    }
}

// Generic architectural silhouettes, not replicas of the individual attractions.
void Landmark(FScene& Scene, const FJsonObject& Obj)
{
    FVector P;
    FString Kind;
    if (!Position(Obj, P) || !Obj.TryGetStringField(TEXT("kind"), Kind)) return;
    const FPlacement L{Scene, P, FQuat(Up, -Value(Obj, TEXT("yaw"))), std::clamp(Value(Obj, TEXT("scale"), 1.), .25, 6.)};
    constexpr uint32 White = 0xf0e8db, Red = 0xac4031, Blue = Steel | 0x32516a;
    if (Kind == TEXT("castle"))
    {
        L.Part(Box, Stone, {0, 0, 6}, {24, 13, 15});
        L.Part(Box, Stone, {0, 0, 16}, {10, 9, 9});
        for (double X : {-10., 10.})
        {
            for (double Y : {-5., 5.})
            {
                L.Part(Cylinder, Stone, {X, Y, 8}, {5, 5, 19});
                L.Part(Cone, Blue, {X, Y, 21}, {6.2, 6.2, 8});
            }
        }
        L.Part(Cone, Blue, {0, 0, 25}, {15, 14, 11});
        L.Part(Box, Slate, {0, 6.5, 3}, {4, .4, 6.5});
    }
    else if (Kind == TEXT("church"))
    {
        L.Part(Box, Stone, {0, 0, 4.6}, {18, 9, 11});
        for (double Side : {-1., 1.})
            L.Part(Box, Red, {0, Side * 2.4, 11.1}, {19, 6.1, .4}, FQuat(FVector(1, 0, 0), -Side * .52));
        L.Part(Box, Stone, {6, 0, 10}, {5, 5, 21});
        L.Part(Box, Slate, {6, 0, 17.75}, {5.1, 5.1, 1.8});
        L.Part(Cone, Blue, {6, 0, 25}, {7.4, 7.4, 10});
        L.Beam(Trim, {6, 0, 29}, {6, 0, 32}, .22);
        L.Beam(Trim, {5.2, 0, 31}, {6.8, 0, 31}, .22);
    }
    else if (Kind == TEXT("lighthouse"))
    {
        for (int32 I = 0; I < 5; ++I)
        {
            const double D = 6. - I * .45;
            L.Part(Cylinder, I % 2 ? Red : White, {0, 0, 2. + I * 4.}, {D, D, 4.05});
        }
        L.Part(Cylinder, Slate, {0, 0, 20}, {6.6, 6.6, .6});
        L.Part(Cylinder, Warm, {0, 0, 21.7}, {3.4, 3.4, 3.});
        L.Part(Cone, Red, {0, 0, 24.3}, {5., 5., 2.5});
    }
    else if (Kind == TEXT("airport"))
    {
        L.Part(Cylinder, Stone, {0, 0, 11}, {6, 6, 25});
        L.Part(Cylinder, Glass, {0, 0, 25}, {10, 10, 4});
        L.Part(Cylinder, Trim, {0, 0, 27}, {11, 11, .6});
        L.Beam(Trim, {0, 0, 27}, {0, 0, 34}, .35);
        L.Part(Ball, Warm, {0, 0, 34}, {.6, .6, .6});
    }
    else if (Kind == TEXT("monument"))
    {
        L.Part(Box, Stone, {0, 0, .6}, {6, 6, 2.1});
        L.Part(Box, Stone, {0, 0, 6}, {2.2, 2.2, 9});
        L.Part(Cone, Trim, {0, 0, 12}, {3.2, 3.2, 3.8});
    }
    else if (Kind == TEXT("marina"))
    {
        L.Part(Box, 0x876344, {0, 0, .28}, {28, 1.9, .55});
        for (int32 I = 0; I < 5; ++I)
        {
            const double X = (I - 2) * 5., Y = I % 2 ? 6. : -6.;
            L.Part(Ball, White, {X, Y, .25}, {3.75, 9, 2.1});
            L.Part(Box, Blue, {X, Y, 1.35}, {2.6, 4.6, 1.});
            L.Part(Box, White, {X, Y, 1.95}, {2.9, 5, .3});
            L.Beam(Trim, {X, Y, 1.6}, {X, Y, 8. + I}, .09);
        }
    }
    else if (Kind == TEXT("stadium"))
    {
        L.Part(Cylinder, 0x557b38, {0, 0, 0}, {50, 30, .8});
        for (int32 I = 0; I < 32; ++I)
        {
            const double T = I * Pi / 16., C = std::cos(T), S = std::sin(T);
            const FQuat Q(Up, std::atan2(28 * S, 19 * C));
            L.Part(Box, Stone, {28 * C, 19 * S, 4.5}, {8, 6.5, 11}, Q);
            L.Part(Box, Blue, {28 * C, 19 * S, 8.5}, {8.3, 6.6, 1.45}, Q);
            L.Part(Box, White, {28 * C, 19 * S, 10.3}, {10.2, 7, .7}, Q);
        }
    }
    else if (Kind == TEXT("ferris_wheel"))
    {
        const FVector Hub(0, 0, 19);
        for (double X : {-7., 7.})
            for (double Y : {-4., 4.}) L.Beam(Blue, {X, Y, 0}, Hub, .65);
        FVector Last = Hub + FVector(16, 0, 0);
        for (int32 I = 1; I <= 32; ++I)
        {
            const double T = I * Pi / 16.;
            const FVector Rim = Hub + FVector(16 * std::cos(T), 0, 16 * std::sin(T));
            L.Beam(White, Last, Rim, .33);
            if (I % 2 == 0)
            {
                L.Beam(Trim, Hub, Rim, .14);
                L.Part(Box, I % 4 ? Blue : Red, Rim - Up, {1.9, 2.3, 2});
            }
            Last = Rim;
        }
    }
    else if (Kind == TEXT("coaster"))
    {
        FVector Last(23, 0, 11);
        for (int32 I = 1; I <= 48; ++I)
        {
            const double T = I * Pi / 24.;
            const FVector Rail(23 * std::cos(T), 11 * std::sin(T), 11 + 6 * std::sin(3 * T) + 2 * std::sin(5 * T));
            L.Beam(Red, Last, Rail, .65);
            if (I % 2 == 0) L.Beam(Trim, {Rail.X, Rail.Y, 0}, Rail, .45);
            Last = Rail;
        }
    }
}

void Populate(AActor* Owner, const TSharedPtr<FJsonObject>& Meta)
{
    FScene Scene;
    Objects(*Meta, TEXT("buildings"), [&](const FJsonObject& Obj) { Building(Scene, Obj); });
    Objects(*Meta, TEXT("polyBuildings"), [&](const FJsonObject& Obj)
    {
        double Base, Height;
        if (Number(Obj, TEXT("y"), Base) && Number(Obj, TEXT("h"), Height) && Height > 0 && Height <= 1000)
            Polygon(Scene, Obj, Base, Slate, Height);
    });
    Objects(*Meta, TEXT("trees"), [&](const FJsonObject& Obj) { Tree(Scene, Obj); });
    Objects(*Meta, TEXT("landmarks"), [&](const FJsonObject& Obj) { Landmark(Scene, Obj); });
    Objects(*Meta, TEXT("crossRoads"), [&](const FJsonObject& Obj) { CrossRoad(Scene, Obj); });
    Objects(*Meta, TEXT("streetLights"), [&](const FJsonObject& Obj) { StreetLight(Scene, Obj); });
    Objects(*Meta, TEXT("intersections"), [&](const FJsonObject& Obj) { Intersection(Scene, Obj); });
    Water(Scene, *Meta);
    Scene.Commit(Owner);
}
} // namespace ApexScenery

void BuildApexScenery(AActor* Owner, const TSharedPtr<FJsonObject>& Meta)
{
    if (IsValid(Owner) && Owner->GetRootComponent() && Meta) ApexScenery::Populate(Owner, Meta);
}

void UpdateApexScenery(AActor* Owner, int32 Mode)
{
    if (!IsValid(Owner)) return;
    TInlineComponentArray<UMeshComponent*, 64> Meshes;
    Owner->GetComponents(Meshes);
    for (UMeshComponent* Mesh : Meshes)
    {
        if (!IsValid(Mesh) || Mesh->ComponentTags.IsEmpty()) continue;
        for (const ApexScenery::FWeatherSlot& Slot : ApexScenery::WeatherSlots)
        {
            if (!Mesh->ComponentHasTag(Slot.Tag)) continue;
            if (auto* MID = Cast<UMaterialInstanceDynamic>(Mesh->GetMaterial(0)))
                ApexScenery::SetWeather(MID, Slot.Finish, Mode);
            break;
        }
    }
}
