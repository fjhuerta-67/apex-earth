#include "ApexCarVisuals.h"

#include "ApexCarMesh.h"
#include "ApexTypes.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "HAL/FileManager.h"
#include "GameFramework/Pawn.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialInterface.h"
#include "Misc/PackageName.h"
#include "Misc/Paths.h"
#include "PixelFormat.h"
#include "Serialization/Archive.h"
#include "ProceduralMeshComponent.h"
#include "TextureResource.h"
#include "UObject/UObjectGlobals.h"

#include <algorithm>
#include <cmath>
#include <vector>

// Geometry is authored in centimetres from the road at the axle midpoint.
// Only Build converts that frame to the simulator's centre of gravity.
namespace ApexCarArt
{
constexpr double Pi = ApexEarth::kPi;
const FVector X(1, 0, 0), Y(0, 1, 0), Z(0, 0, 1);

double Blend(double A, double B, double T) { return A + (B - A) * T; }
double Ramp(double A, double B, double V)
{
    const double T = std::clamp((V - A) / (B - A), 0., 1.);
    return T * T * (3 - 2 * T);
}

// Batch by finish, not by individual spoke, vent, switch or instrument tick.
enum EFinish
{
    Enamel, Rubber, Graphite, Leather, Alloy, Steel, Inlay, Glass, Red,
    Reflector, Beam, Amber, Running, Stop, DialInk, DialRed, Count
};

struct FSection
{
    TArray<FVector> Points, Normals;
    TArray<int32> Indices;
    TArray<FVector2D> UV;
    TArray<FProcMeshTangent> Tangents;

    void Vertex(const FVector& P, const FVector& N, double U, double V)
    {
        Points.Add(P);
        Normals.Add(N);
        UV.Emplace(U, V);
        const FVector Axis = std::abs(N.Z) < .95 ? Z : Y;
        Tangents.Emplace(FVector::CrossProduct(Axis, N).GetSafeNormal(), false);
    }

    // Unreal's visible winding uses the reverse cross of the two triangle edges.
    void Triangle(int32 A, int32 B, int32 C)
    {
        const FVector Face = FVector::CrossProduct(Points[C] - Points[A], Points[B] - Points[A]);
        if (Face.SizeSquared() < 1e-14) return;
        if (FVector::DotProduct(Face, Normals[A] + Normals[B] + Normals[C]) < 0) std::swap(B, C);
        Indices.Add(A);
        Indices.Add(B);
        Indices.Add(C);
    }
};

struct FMesh
{
    FSection Sections[Count];

    // Sample a continuous parametric patch; derivatives also smooth the wrap
    // seam of a lathed wheel or steering rim. Hint selects the exterior side.
    template <typename FPoint, typename FHint>
    void Patch(EFinish Finish, int32 Nu, int32 Nv, FPoint Point, FHint Hint)
    {
        FSection& S = Sections[Finish];
        const int32 Start = S.Points.Num();
        for (int32 I = 0; I <= Nu; ++I)
        {
            const double U = double(I) / Nu;
            for (int32 J = 0; J <= Nv; ++J)
            {
                const double V = double(J) / Nv;
                const FVector Du = Point(U + .0001, V) - Point(U - .0001, V);
                const FVector Dv = Point(U, V + .0001) - Point(U, V - .0001);
                const FVector Out = Hint(U, V);
                FVector N = FVector::CrossProduct(Du.GetSafeNormal(1e-20), Dv.GetSafeNormal(1e-20));
                if (N.SizeSquared() < 1e-10) N = Out;
                if (FVector::DotProduct(N, Out) < 0) N = -N;
                S.Vertex(Point(U, V), N.GetSafeNormal(), U, V);
                if (I && J)
                {
                    const int32 D = Start + I * (Nv + 1) + J;
                    S.Triangle(D - Nv - 2, D - 1, D);
                    S.Triangle(D - Nv - 2, D, D - Nv - 1);
                }
            }
        }
    }

    void Panel(EFinish Finish, FVector A, FVector B, FVector C, FVector D, FVector Out)
    {
        FSection& S = Sections[Finish];
        const int32 I = S.Points.Num();
        FVector N = FVector::CrossProduct(C - A, D - B).GetSafeNormal();
        if (FVector::DotProduct(N, Out) < 0) N = -N;
        S.Vertex(A, N, 0, 0);
        S.Vertex(B, N, 1, 0);
        S.Vertex(C, N, 1, 1);
        S.Vertex(D, N, 0, 1);
        S.Triangle(I, I + 1, I + 2);
        S.Triangle(I, I + 2, I + 3);
    }

    // Oriented block with half-axis vectors, or axis-aligned full dimensions.
    void Block(EFinish Finish, FVector P, FVector A, FVector B, FVector C)
    {
        for (double Side : {-1., 1.})
        {
            const FVector F = P + A * Side, R = P + B * Side, T = P + C * Side;
            Panel(Finish, F-B-C, F+B-C, F+B+C, F-B+C, A * Side);
            Panel(Finish, R-A-C, R+A-C, R+A+C, R-A+C, B * Side);
            Panel(Finish, T-A-B, T+A-B, T+A+B, T-A+B, C * Side);
        }
    }
    void Box(EFinish Finish, FVector P, double L, double W, double H)
    {
        Block(Finish, P, X * (.5 * L), Y * (.5 * W), Z * (.5 * H));
    }

    // A and B are ellipse radii. Extend along the local normal to form a bezel.
    void Disc(EFinish Finish, FVector P, FVector A, FVector B, double Depth, int32 Steps = 32)
    {
        const FVector Axis = FVector::CrossProduct(A, B).GetSafeNormal();
        const FVector Half = Axis * (.5 * Depth);
        auto Edge = [&](double T) { return A * std::cos(T) + B * std::sin(T); };
        Patch(Finish, Steps, 1, [&](double U, double V) { return P + Edge(U * 2 * Pi) + Half * (V * 2 - 1); },
            [&](double U, double) { return Edge(U * 2 * Pi); });
        FSection& S = Sections[Finish];
        for (double Side : {-1., 1.})
        {
            const FVector C = P + Half * Side;
            const int32 I = S.Points.Num();
            S.Vertex(C, Axis * Side, .5, .5);
            for (int32 J = 0; J <= Steps; ++J)
            {
                const double T = J * 2 * Pi / Steps;
                S.Vertex(C + Edge(T), Axis * Side, .5 + .5 * std::cos(T), .5 + .5 * std::sin(T));
                if (J) S.Triangle(I, I + J, I + J + 1);
            }
        }
    }
    void Rod(EFinish Finish, FVector A, FVector B, double R, int32 Steps = 8)
    {
        const FVector Axis = (B - A).GetSafeNormal();
        const FVector U = FVector::CrossProduct(Axis, std::abs(Axis.Z) < .95 ? Z : Y).GetSafeNormal();
        Disc(Finish, (A + B) * .5, U * R, FVector::CrossProduct(Axis, U) * R, (B - A).Size(), Steps);
    }
    void Ring(EFinish Finish, FVector P, FVector A, FVector B, double Radius, int32 Steps = 48)
    {
        const FVector Axis = FVector::CrossProduct(A, B).GetSafeNormal();
        auto Curve = [&](double U) { return A * std::cos(U * 2 * Pi) + B * std::sin(U * 2 * Pi); };
        auto Normal = [&](double U, double V) {
            return Curve(U).GetSafeNormal() * std::cos(V * 2 * Pi) + Axis * std::sin(V * 2 * Pi);
        };
        // Retain full circumference resolution. Sub-centimetre pinstripes and
        // tire grooves don't need the same cross-section as the steering rim.
        const int32 Sides = Radius < .35 ? 4 : Radius < 1.5 ? 6 : 8;
        Patch(Finish, Steps, Sides, [&](double U, double V) { return P + Curve(U) + Normal(U, V) * Radius; }, Normal);
    }
};

enum class EFamily { Coupe, Fastback, Classic, Notch };

struct FShape
{
    EFamily Family;
    double HalfBase, Front, Rear, Width, Height, FrontR, RearR;
    // Greenhouse corners: front sill, front roof, rear roof and backlight sill.
    double Sill, A, B, C, D, Nose, Tail, Tuck, EyeX, EyeZ, TireF, TireR;
    int32 Spokes;

    explicit FShape(const ApexEarth::CarSpec& Spec)
    {
        const std::string& Id = Spec.visualId.empty() ? Spec.id : Spec.visualId;
        HalfBase = (Spec.frontAxleDistM + Spec.rearAxleDistM) * 50;
        FrontR = Spec.frontWheelRadiusM * 100;
        RearR = Spec.rearWheelRadiusM * 100;
        Width = Spec.widthM * 50;
        Height = Spec.heightM * 100;
        const double Overhang = std::max(2 * std::max(FrontR, RearR) + 20., Spec.lengthM * 100 - HalfBase * 2);
        double Split;
        if (Id == "mini_r58_jcw")
        {
            Family = EFamily::Coupe;
            Split = .55; Sill = 87; Nose = 68; Tail = 84; Tuck = 14;
            A = 65; B = 18; C = -83; D = -140; EyeX = -32; EyeZ = 108;
            TireF = TireR = 20.5; Spokes = 8;
        }
        else if (Id == "porsche_959")
        {
            Family = EFamily::Fastback;
            Split = .433; Sill = 78; Nose = 47; Tail = 72; Tuck = 21;
            A = 74; B = 7; C = -62; D = -158; EyeX = -26; EyeZ = 100;
            TireF = 23.5; TireR = 25.5; Spokes = 5;
        }
        else if (Id == "bmw_2002_turbo")
        {
            Family = EFamily::Classic;
            Split = .436; Sill = 84; Nose = 72; Tail = 78; Tuck = 10;
            A = 55; B = 20; C = -89; D = -136; EyeX = -32; EyeZ = 112;
            TireF = TireR = 18.5; Spokes = 12;
        }
        else
        {
            Family = EFamily::Notch;
            Split = .494; Sill = 85; Nose = 65; Tail = 79; Tuck = 14;
            A = 68; B = 15; C = -91; D = -145; EyeX = -29; EyeZ = 109;
            TireF = TireR = 18.5; Spokes = 6;
        }
        Front = HalfBase + Overhang * Split;
        Rear = -HalfBase - Overhang * (1 - Split);
        EyeZ = std::min(EyeZ, Height - 19);
    }
    bool Coupe() const { return Family == EFamily::Coupe; }
    bool Fast() const { return Family == EFamily::Fastback; }
    bool Classic() const { return Family == EFamily::Classic; }
    bool Notch() const { return Family == EFamily::Notch; }

    double Breadth(double U) const
    {
        const double Waist = 1 - Ramp(0, HalfBase, std::abs(U));
        const double Ends = Ramp(HalfBase + 13, Front, U) + Ramp(-HalfBase - 13, Rear, U);
        return Width - (Fast() ? 8 : 2) * Waist - (Classic() ? 3 : 8) * Ends;
    }
    double Deck(double U) const
    {
        return Sill + (Nose - Sill) * Ramp(A, Front, U) + (Tail - Sill) * Ramp(D, Rear, U);
    }
    double Shoulder(double U) const
    {
        const double Haunch = 1 - Ramp(0, 73, std::abs(std::abs(U) - HalfBase));
        return Deck(U) - 2 + (Fast() ? 11 : 3) * Haunch;
    }
    double Flank(double U, double H) const
    {
        const double T = Ramp(18, Shoulder(U), H);
        return Breadth(U) - 4 * Ramp(36, 14, H) - 2 * Ramp(Shoulder(U) - 10, Shoulder(U), H)
             + (Classic() ? .45 : 1.65) * std::sin(T * Pi);
    }
    // Tuck the bumpers under and sweep the hood corners around the lamps.
    // Evaluate on all three adjoining skins so their boundary rings coincide.
    double Wrap(double U, double V, double H) const
    {
        const double FrontEnd = Ramp(HalfBase + 37, Front, U);
        const double RearEnd = Ramp(-HalfBase - 37, Rear, U);
        const double Corner = Ramp(.73, 1.12, std::abs(V));
        const double Roll = Ramp(43, 14, H);
        const double Crown = Ramp(Nose - 8, Nose + 2, H);
        return U - FrontEnd * ((Fast() ? 17 : Classic() ? 6 : 12) * Corner + 4 * Roll + (Coupe() ? 6 : 1) * Crown)
                 + RearEnd * ((Classic() ? 5 : 9) * Corner + 3 * Roll);
    }
    // Exact cut-line shared by the side skin, lip and wheel-house liners.
    double Cut(double U) const
    {
        const double R = U > 0 ? FrontR : RearR;
        const double Delta = std::abs(std::abs(U) - HalfBase);
        const double Arch = R + 4;
        if (Delta > Arch) return Blend(R, 14, Ramp(Arch, Arch + 2, Delta));
        return R + Arch * std::sqrt(std::max(0., 1 - Delta * Delta / (Arch * Arch)));
    }
    FVector Edge(double U, double Side) const { return {U, Side * (Breadth(U) - 2), Shoulder(U)}; }
    FVector Roof(double U, double V) const
    {
        const double Crown = std::sin(U * Pi);
        return {Blend(C, B, U), V * (Width - Tuck - 5 + 2 * Crown), Height - 3 + 3 * Crown - 3 * V * V};
    }
};

void Hull(const FShape& S, FMesh& Body, FMesh& Windows)
{
    auto Up = [](double, double) { return Z; };
    auto Top = [&](double U, double V) {
        const double Arc = V * V;
        const double H = Blend(S.Deck(U), S.Shoulder(U), Arc * Arc) + 1.7 * (1 - Arc);
        return FVector(S.Wrap(U, V, H), V * (S.Breadth(U) - 2), H);
    };
    for (double Side : {-1., 1.})
    {
        auto Out = [&](double, double) { return Y * Side; };
        auto End = [&](double, double) { return X * Side; };
        const double Cap = Side > 0 ? S.Front : S.Rear;
        const double Foot = Side > 0 ? S.A : S.D;
        const double RoofEnd = Side > 0 ? 1. : 0.;
        Body.Patch(Enamel, 38, 24, [&](double U, double V) { return Top(Blend(Foot, Cap, U), V * 2 - 1); }, Up);
        Body.Patch(Enamel, 32, 16, [&](double U, double V) {
            const double W = U * 2 - 1;
            const FVector P = Top(Cap, W);
            const double H = Blend(14, P.Z, V);
            const double Seam = S.Flank(Cap, P.Z) - (S.Breadth(Cap) - 2);
            return FVector(S.Wrap(Cap, W, H), W * (S.Flank(Cap, H) - V * Seam), H);
        }, End);
        auto SidePoint = [&](double U, double H) { return FVector(S.Wrap(U, 1, H), Side * S.Flank(U, H), H); };
        if (S.Coupe())
        {
            // Split bonnet stripes, with a fine pinline on the outboard edge.
            for (double Stripe : {.39, .51})
                Body.Patch(Graphite, 36, 2, [&](double U, double V) {
                    return Top(Blend(S.A + 3, S.Front - 4, U), Side * (Stripe + V * (Stripe < .5 ? .095 : .015))) + Z * .2;
                }, Up);
        }
        auto Station = [&](double U) { return Blend(S.Rear, S.Front, U); };
        Body.Patch(Enamel, 300, 10, [&](double U, double V) {
            const double T = Station(U);
            return SidePoint(T, Blend(S.Cut(T), S.Shoulder(T), V));
        }, Out);
        // Recess a continuous dark arch liner behind each moving tire.
        Body.Patch(Rubber, 300, 1, [&](double U, double V) {
            const double T = Station(U);
            return SidePoint(T, S.Cut(T)) - Y * (Side * V * 35);
        }, [](double, double) { return -Z; });
        for (double Axle : {-S.HalfBase, S.HalfBase})
        {
            const double Radius = (Axle > 0 ? S.FrontR : S.RearR) + 4;
            Body.Patch(S.Coupe() ? Graphite : Enamel, 52, 5, [&](double U, double V) {
                const double Angle = U * Pi;
                const double R = Radius + (S.Classic() ? 6 : 3.5) * V;
                return SidePoint(Axle + R * std::cos(Angle), Radius - 4 + R * std::sin(Angle))
                    + Y * (Side * (.25 + (S.Classic() ? 3.3 : 2.0) * (1 - V * V)));
            }, Out);
            if (S.Classic())
            {
                for (int32 I = 0; I < 7; ++I)
                {
                    const double T = (I + .5) * Pi / 7;
                    const FVector P = SidePoint(Axle + (Radius + 3) * std::cos(T), Radius - 4 + (Radius + 3) * std::sin(T));
                    Body.Disc(Steel, P + Y * (Side * 2.8), X * .58, Z * .58, .6, 8);
                }
            }
        }
        const double SillWidth = S.Width - (S.Fast() ? 7 : 2);
        Body.Box(S.Coupe() ? Graphite : Enamel, {0, Side * (SillWidth - 3), 16}, S.HalfBase * 2 - 74, 8, 6);
        // Shut lines follow the curved skin. Chrome belt on the classic, matte black elsewhere.
        for (int32 I = 0; I < 24; ++I)
        {
            const double L = Blend(S.D, S.A, I / 24.), R = Blend(S.D, S.A, (I + 1) / 24.);
            Body.Rod(S.Classic() ? Steel : Rubber, S.Edge(L, Side), S.Edge(R, Side), 1.25);
            if ((S.Classic() || S.Notch()) && S.Cut(L) < 45 && S.Cut(R) < 45)
                Body.Rod(Graphite, SidePoint(L, 48), SidePoint(R, 48), S.Classic() ? .9 : 1.7);
        }
        const double Post = S.Coupe() ? -65 : -54;
        for (double Seam : {Post, S.A - 5})
        {
            for (int32 I = 0; I < 12; ++I)
            {
                const double H0 = Blend(19, S.Shoulder(Seam), I / 12.);
                const double H1 = Blend(19, S.Shoulder(Seam), (I + 1) / 12.);
                Body.Rod(Rubber, SidePoint(Seam, H0), SidePoint(Seam, H1), .23, 5);
            }
        }
        const FVector Handle = SidePoint(Post + 13, S.Sill - 14);
        Body.Disc(Graphite, Handle, X * 9, Z * 2.3, 1.6, 20);
        Body.Rod(S.Classic() || S.Coupe() ? Steel : Enamel, Handle - X * 7 + Y * Side, Handle + X * 7 + Y * Side, 1.1);
        // The side windows meet the actual roof arc, with a separate bright surround.
        auto SideGlass = [&](double U, double V) {
            return S.Edge(Blend(S.D, S.A, U), Side) * (1 - V) + S.Roof(U, Side) * V;
        };
        Windows.Patch(Glass, 28, 3, SideGlass, Out);
        Body.Rod(Graphite, SideGlass(.39, 0), SideGlass(.39, 1), S.Classic() ? 1.5 : 2.7);
        const double RearPillar = S.Classic() ? .12 : .19;
        auto CPost = [&](double U, double V) { return SideGlass(U * RearPillar, V) + Y * (Side * .4); };
        Body.Patch(S.Coupe() ? Graphite : Enamel, 5, 2, CPost, Out);
        Body.Patch(Leather, 5, 2, CPost, [&](double, double) { return -Y * Side; });
        for (int32 I = 0; I < 12; ++I)
            Body.Rod(S.Classic() ? Steel : Graphite, S.Roof(I / 12., Side), S.Roof((I + 1) / 12., Side), 2.1);
        // Screen viewed across the car, sweeping from the scuttle to the header.
        auto Screen = [&](double U, double V) {
            const double Across = U * 2 - 1;
            return Top(Foot, Across) * (1 - V) + S.Roof(RoofEnd, Across) * V
                + X * (Side * 3 * std::sin(Pi * V) * (1 - Across * Across));
        };
        Windows.Patch(Glass, 24, 8, Screen, End);
        for (double H : {0., 1.})
        {
            Body.Rod(Graphite, Screen(H, 0), Screen(H, 1), 3.2, 12);
            Body.Rod(S.Coupe() ? Graphite : Enamel, Screen(H, 0) + X * Side, Screen(H, 1) + X * Side, 2.8, 12);
            for (int32 I = 0; I < 16; ++I)
                Body.Rod(Graphite, Screen(I / 16., H), Screen((I + 1) / 16., H), 1.65);
        }
        // Exterior mirror body, stem and recessed, brushed-metal insert.
        const FVector Mirror(S.A - 22, Side * (S.Width + 9), S.Sill + 9);
        Body.Rod(Rubber, S.Edge(S.A - 17, Side), Mirror, 2.1);
        Body.Disc(S.Coupe() ? Red : Enamel, Mirror, Y * 10.5, Z * 5.7, 7);
        Body.Disc(Rubber, Mirror - X * 3.6, Y * 9.8, Z * 5, 1.0);
        Body.Disc(Steel, Mirror - X * 4.2, Y * 9.1, Z * 4.4, .5);
    }
    auto Roof = [&](double U, double V) { return S.Roof(U, V * 2 - 1); };
    Body.Patch(S.Coupe() ? Graphite : Enamel, 28, 16, Roof, Up);
    Body.Patch(Leather, 28, 16, Roof, [](double, double) { return -Z; });
    Body.Box(Rubber, {0, 0, 16}, 2 * S.HalfBase + 65, 2 * S.Width - 58, 5);
    Body.Box(Graphite, {S.D + 9, 0, 49}, 18, 2 * S.Width - 66, 59);
    for (double Side : {-1., 1.})
    {
        const FVector P(S.A - 3, Side * 31, S.Sill + 4);
        Body.Rod(Rubber, P + X, P + Y * 42 + Z * 2, .6);
        Body.Rod(Rubber, P + Y * 11 + Z, P + Y * 51 + Z * 2, .8);
    }
}

// Keep the hot emitter inside the housing. Faceted reflector flutes, a dark
// cutoff and a small curved lens catch the light without a translucent quad.
void Headlight(FMesh& M, FVector Center, FVector Vertical, double RadiusY, double RadiusZ)
{
    const FVector Forward = FVector::CrossProduct(Y, Vertical).GetSafeNormal();
    const double R = std::min(RadiusY, RadiusZ) * .41;
    M.Disc(Reflector, Center, Y * RadiusY, Vertical * RadiusZ, .9);
    for (int32 I = 0; I < 16; ++I)
    {
        const double T = I * Pi / 8;
        const FVector Radial = Y * std::sin(T) + Vertical * std::cos(T);
        const FVector Tangent = (Y * std::cos(T) - Vertical * std::sin(T)) * .14;
        const FVector A = Center + Forward * .48 + Radial * (R + .58);
        const FVector B = Center + Forward * .54 + Y * (RadiusY * .94 * std::sin(T))
                         + Vertical * (RadiusZ * .94 * std::cos(T));
        M.Panel(Steel, A - Tangent, A + Tangent, B + Tangent, B - Tangent, Forward);
    }
    const FVector Hub = Center + Forward * .63;
    M.Disc(Graphite, Hub, Y * (R + .72), Vertical * (R + .72), .35, 20);
    M.Ring(Steel, Hub + Forward * .2, Y * (R + .12), Vertical * (R + .12), .19, 24);
    M.Patch(Beam, 20, 3, [&](double U, double V) {
        const double Angle = U * 2 * Pi;
        return Hub + Forward * (.24 + R * .22 * (1 - V * V))
             + (Y * std::cos(Angle) + Vertical * std::sin(Angle)) * (R * V);
    }, [&](double, double) { return Forward; });
}

void Fascias(const FShape& S, FMesh& M)
{
    const double F = S.Front, R = S.Rear, W = S.Width;
    const double LightY = W - (S.Classic() ? 20 : 24);
    M.Box(Graphite, {F - 1, 0, 28}, 6, W * 1.52, 13);
    M.Box(Rubber, {F - 3, 0, 14}, 13, W * 1.68, 3);
    M.Box(Graphite, {R + 1, 0, 21}, 8, W * 1.57, 12);
    M.Box(Rubber, {R - 1, 0, 42}, 3, 51, 15);
    M.Box(Inlay, {R - 2.6, 0, 42}, .6, 46, 11);
    for (int32 I = -3; I <= 3; ++I) M.Box(Graphite, {R - 3, I * 4.8, 42}, .4, 2.8, 6);
    for (int32 I = -11; I <= 11; ++I) M.Box(Rubber, {F + 2.2, I * 5., 28}, .8, .75, 12);
    for (double Side : {-1., 1.})
    {
        auto Face = [&](double U, double V, double H) { return FVector(U, V * Side, H); };
        if (S.Coupe() || S.Classic())
        {
            const FVector P = Face(F + 1, LightY, S.Coupe() ? 59 : 57);
            const double RY = S.Coupe() ? 11.5 : 9;
            const double RZ = S.Coupe() ? 14 : 9;
            if (S.Coupe())
            {
                M.Patch(Enamel, 40, 7, [&](double U, double V) {
                    const double T = 2 * Pi * U;
                    const double Scale = 1 - .55 * V * V;
                    return P + FVector(1 - 30 * V, std::cos(T) * 14 * Scale, std::sin(T) * 17 * Scale);
                }, [](double U, double) { return FVector(0, std::cos(2 * Pi * U), std::sin(2 * Pi * U)); });
            }
            M.Disc(Graphite, P - X, Y * (RY + 1.5), Z * (RZ + 1.5), 7);
            M.Ring(Steel, P + X * 2.8, Y * RY, Z * RZ, 1.2);
            Headlight(M, P + X * 2.65, Z, RY - 1, RZ - 1);
        }
        if (S.Coupe())
        {
            const FVector P = Face(R - 1, LightY + 4, 60);
            M.Disc(Graphite, P + X * 2, Y * 10, Z * 15, 8);
            M.Disc(Stop, P - X * 2.1, Y * 9, Z * 14, 1);
            M.Ring(Running, P - X * 3, Y * 7, Z * 11, .95);
            M.Box(Inlay, P - X * 3, 1, 11, 3);
            M.Disc(Reflector, Face(F + 2.5, 56, 29), Y * 4.1, Z * 4.1, 1);
            M.Disc(Beam, Face(F + 3.15, 56, 29), Y * 1.8, Z * 1.8, .55, 16);
        }
        else if (S.Fast())
        {
            const FVector P = Face(F - 8, LightY, S.Nose + 1);
            const FVector Slant = Z * .69 - X * .724;
            M.Disc(Enamel, P - Z * 5, Y * 16, Slant * 20, 12);
            M.Disc(Rubber, P, Y * 14, Slant * 18, 8);
            Headlight(M, P + (X + Z) * 3, Slant, 12, 16);
            M.Box(Amber, Face(F + 2, 58, 37), 2, 24, 4);
            for (int32 I = 0; I < 4; ++I)
                M.Box(Rubber, Face(R - 1.5, 60, 34 + I * 3), 4, 28, 1.7);
            // Lower intake ahead of each rear wheel.
            const double ScoopX = -S.HalfBase + 56;
            const FVector Intake = Face(ScoopX, S.Flank(ScoopX, 39), 39);
            M.Disc(Rubber, Intake, X * 14, Z * 11, 3);
            M.Ring(Enamel, Intake + Y * (1.6 * Side), X * 14, Z * 11, 1.3);
            for (int32 I = -1; I <= 1; ++I)
                M.Box(Graphite, Intake + Y * (Side * 1.9) + Z * (I * 4.), 25, 1, 1.1);
            M.Rod(Enamel, Face(R + 3, 70, S.Tail - 2), Face(R - 1, 70, S.Tail + 14), 5.5);
        }
        else
        {
            if (S.Classic())
            {
                M.Box(Rubber, Face(F + .7, 43, 57), 2, 60, 22);
                M.Box(Steel, Face(F + 1.3, 6.5, 55), 3, 11.5, 29);
                M.Box(Graphite, Face(F + 3, 6.5, 55), 1, 9.5, 25);
                for (int32 I = 0; I < 5; ++I) M.Box(Steel, Face(F + 3.6, 3 + I * 1.8, 55), 1, .5, 24);
            }
            else
            {
                M.Box(Rubber, Face(F + 1, 48, 54), 2, 45, 16);
                M.Box(Reflector, Face(F + 2.2, 45, 54), 1, 35, 12);
                M.Box(Steel, Face(F + 2.8, 44, 54), .7, .65, 12);
                for (double Offset : {35.5, 53.})
                    Headlight(M, Face(F + 2.5, Offset, 54), Z, 7.5, 5.5);
                M.Box(Amber, Face(F + 2.3, 66, 54), 1, 7, 12);
            }
            M.Box(Graphite, Face(R - 1, 51, 60), 3, 42, 16);
            M.Box(Running, Face(R - 3, 46, 60), 1.4, 30, 12);
            M.Box(Stop, Face(R - 3.8, 51, 61), .65, 17, 7);
            for (int32 I = 0; I < 3; ++I)
                M.Box(Running, Face(R - 4.18, 51, 59 + I * 2.), .16, 17, .36);
            M.Box(Amber, Face(R - 3, 66, 60), 1.4, 8, 12);
            M.Box(Inlay, Face(R - 4, 36, 58), 1, 7, 5);
        }
        M.Disc(Amber, Face(S.HalfBase - 44, S.Flank(S.HalfBase - 44, 61), 61), X * 3.7, Z * 1.6, 1.4, 16);
        if (Side < 0 || S.Coupe() || S.Fast())
        {
            const FVector Tip = Face(R - 2, S.Coupe() ? 5.2 : 53, 17);
            M.Disc(Steel, Tip, Y * 4.7, Z * 4.7, 11);
            M.Disc(Rubber, Tip - X * 5.6, Y * 4, Z * 4, .6);
        }
    }
    if (S.Coupe())
    {
        M.Disc(Rubber, {F + 1, 0, 50}, Y * 40, Z * 15, 3);
        M.Ring(Steel, {F + 2.5, 0, 50}, Y * 40, Z * 15, 1);
        for (int32 I = -2; I <= 2; ++I) M.Box(Graphite, {F + 2.7, 0, 50 + I * 4.}, 1, 74 - I * I * 3, 1.1);
        M.Box(Red, {F + 3.5, 0, 50}, .8, 75, 1.3);
        M.Box(Enamel, {F - 47, 0, S.Deck(F - 47) + 1}, 19, 37, 7);
        M.Box(Rubber, {F - 37, 0, S.Deck(F - 47) + 1}, 1.2, 32, 4);
        M.Box(Graphite, {S.C - 5, 0, S.Height - 3}, 17, 2 * W - 29, 4);
    }
    else if (S.Fast())
    {
        M.Box(Enamel, {R - 1, 0, S.Tail + 14}, 23, 154, 5);
        M.Box(Graphite, {R - 2, 0, 61}, 5, 2 * W - 27, 15);
        M.Box(Running, {R - 5, 0, 61}, 1.6, 2 * W - 31, 10);
        for (double Side : {-1., 1.})
            for (double Height : {59., 63.}) M.Box(Stop, {R - 6, Side * 60, Height}, .65, 26, 3.2);
        for (int32 I = 0; I < 8; ++I) M.Box(Rubber, {R + 12 + 4. * I, 0, S.Deck(R + 12 + 4. * I) + 2}, 2.3, 88, 1.4);
    }
    else
    {
        M.Box(S.Classic() ? Steel : Graphite, {F + 2, 0, 40}, 7, 2 * W - 8, 5);
        M.Box(S.Classic() ? Steel : Graphite, {R - 1, 0, 35}, 7, 2 * W - 8, 5);
        M.Box(S.Classic() ? Rubber : Enamel, {R + 2, 0, S.Tail + 4}, 12, 2 * W - 20, 6);
        if (S.Notch())
        {
            M.Box(Rubber, {F + 1, 0, 54}, 3, 53, 13);
            for (int32 I = -1; I <= 1; ++I) M.Box(Graphite, {F + 2.9, 0, 54 + 3. * I}, 1, 51, 1.1);
            M.Box(Graphite, {R - 1, 0, 60}, 3, 62, 15);
            M.Box(Inlay, {R - 3, 0, 60}, .8, 20, 2.5);
        }
    }
}

// One right-hand wheel, face along +Y. Turn the whole mesh through 180°
// *before* applying the left wheel's spin so the tread travels consistently.
void RoadWheel(const FShape& S, FMesh& M, double R, double Width)
{
    const double W = Width * .5;
    const double Rim = S.Classic() ? R * .565 : S.Notch() ? R * .62 : R * .705;
    const double Face = W * .91;
    auto Radial = [](double T) { return FVector(std::sin(T), 0, std::cos(T)); };
    // Lathe the tread, raised shoulders and recessed rim barrel.
    auto Band = [&](EFinish Finish, double R1, double Y1, double R2, double Y2) {
        M.Patch(Finish, 64, 1, [&](double U, double V) {
            return Radial(U * 2 * Pi) * Blend(R1, R2, V) + Y * Blend(Y1, Y2, V);
        }, [&](double U, double) { return Radial(U * 2 * Pi) * (Y2 - Y1) + Y * (R1 - R2); });
    };
    Band(Rubber, Rim, -Face, R - 2, -W);
    Band(Rubber, R - 2, -W, R, -W * .76);
    Band(Rubber, R, -W * .76, R, W * .76);
    Band(Rubber, R, W * .76, R - 2, W);
    Band(Rubber, R - 2, W, Rim, Face);
    Band(Graphite, Rim, Face, Rim, -Face);
    for (double Offset : {-.46, 0., .46}) M.Ring(Graphite, Y * (Offset * W), X * (R - .15), Z * (R - .15), .22, 64);
    M.Ring(Graphite, Y * (W - .2), X * (R - 3), Z * (R - 3), .24, 64);
    M.Ring(Steel, Y * Face, X * Rim, Z * Rim, .85, 64);
    M.Ring(Alloy, Y * (Face - .9), X * (Rim - 1.1), Z * (Rim - 1.1), 1.25, 64);
    M.Disc(Graphite, Y * 1.5, X * (.81 * Rim), Z * (.81 * Rim), 1.8, 48);
    M.Disc(Steel, Y * 2, X * (.77 * Rim), Z * (.77 * Rim), 1.3, 48);
    for (int32 I = 0; I < 32; ++I)
    {
        const FVector P = Radial(I * Pi / 16) * ((I % 2 ? .7 : .63) * Rim);
        M.Disc(Graphite, P + Y * 2.7, X * .44, Z * .44, .2, 6);
    }
    for (int32 I = 0; I < S.Spokes; ++I)
    {
        const double T = I * 2 * Pi / S.Spokes;
        const FVector A = Radial(T), B = Radial(T + Pi * .5);
        const double Thickness = S.Fast() ? 3.4 : S.Classic() ? 1.1 : 2.1;
        const FVector Center = A * (.58 * Rim) + Y * (Face - 1.4);
        M.Block(Alloy, Center, A * (.42 * Rim) + Y * 1.1, B * Thickness, Y * 1.2);
        if (S.Coupe()) M.Block(Graphite, Center + Y * 1.3, A * (.31 * Rim) + Y * .81, B * .42, Y * .16);
    }
    M.Disc(Alloy, Y * (Face - 1.7), X * 6.5, Z * 6.5, 4);
    M.Disc(Graphite, Y * (Face + .5), X * 3, Z * 3, 1);
    M.Ring(Steel, Y * (Face + 1), X * 2.6, Z * 2.6, .2);
    const int32 Lugs = S.Fast() ? 5 : 4;
    for (int32 I = 0; I < Lugs; ++I)
        M.Disc(Rubber, Y * (Face + .6) + Radial(I * 2 * Pi / Lugs) * 4.8, X * .93, Z * .93, .8, 6);
}

void HandWheel(const FShape& S, FMesh& M)
{
    const double R = S.Classic() ? 18.2 : 17.1;
    M.Ring(Leather, FVector::ZeroVector, Y * R, Z * R, S.Classic() ? 1.45 : 1.95, 64);
    M.Ring(Graphite, -X * 1.3, Y * (R - 1.3), Z * (R - 1.3), .28, 64);
    M.Box(Red, {0, 0, R}, 4, 1.7, 4);
    // Folded edge and recessed stitches, batched into the rim's existing slots.
    const double ThreadDepth = S.Classic() ? 1.05 : 1.65;
    for (int32 I = 0; I < 88; ++I)
    {
        const double A = I * 2 * Pi / 88;
        const FVector V = Y * std::cos(A) + Z * std::sin(A);
        const FVector H = (Z * std::cos(A) - Y * std::sin(A)) * .3 + V * .19;
        const FVector C = V * (R - .94) - X * (ThreadDepth + .13);
        M.Panel(S.Coupe() ? Red : Graphite, C-H-V*.08, C+H-V*.08, C+H+V*.08, C-H+V*.08, -X);
    }
    for (double Side : {-1., 1.})
    {
        const FVector P(1, Side * 10, -1.1);
        M.Block(Leather, P, X * 1.3, Y * 7 - Z * (.7 * Side), Z * 2.15);
        M.Block(S.Classic() ? Steel : Graphite, P - X * 1.4, X * .25, Y * 5.1 - Z * (.5 * Side), Z * 1.5);
        for (int32 I = 0; I < 3; ++I)
        {
            const FVector Button = P + FVector(-1.75, (I - 1) * 2.35 * Side, 0);
            M.Disc(Rubber, Button, Y * .73, Z * .73, .4, 12);
            if (!S.Classic()) M.Box(Inlay, Button - X * .3, .12, .8, .17);
        }
        if (S.Fast()) M.Rod(Graphite, {1, 0, -2}, {0, Side * 10, -13.7}, 1.55);
    }
    if (!S.Fast())
    {
        M.Box(Leather, {1, 0, -10}, 3, 4.7, 14);
        M.Box(S.Coupe() ? Red : Alloy, {-.55, 0, -10}, .44, 2.2, 10);
    }
    M.Disc(Leather, FVector::ZeroVector, Y * 6.1, Z * 5, 5);
    M.Ring(Alloy, -X * 2.5, Y * 3.4, Z * 3.4, .24);
    M.Disc(Graphite, -X * 2.5, Y * 3.1, Z * 3.1, .7);
    for (int32 I = -1; I <= 1; ++I) M.Box(I ? Alloy : Red, {-3, I * 1.2, 0}, .4, .7, 1.8 + .6 * I);
}

// A simple seven-segment font, in the dial face mesh, without per-label
// text components, world-space widgets or runtime font dependencies.
void Numeral(FMesh& M, FVector P, int32 Value, double Size)
{
    static constexpr int32 Mask[] = {0x3f, 6, 0x5b, 0x4f, 0x66, 0x6d, 0x7d, 7, 0x7f, 0x6f};
    static constexpr double Px[] = {0, .5, .5, 0, -.5, -.5, 0};
    static constexpr double Py[] = {1, .5, -.5, -1, -.5, .5, 0};
    const int32 Digits = Value >= 100 ? 3 : Value >= 10 ? 2 : 1;
    for (int32 I = 0; I < Digits; ++I)
    {
        const FVector Center = P + Y * (Size * ((Digits - 1) * .5 - I) * 1.55);
        for (int32 J = 0; J < 7; ++J)
        {
            if (!(Mask[Value % 10] & (1 << J))) continue;
            const FVector C = Center + (Y * Px[J] + Z * Py[J]) * Size;
            const FVector A = Y * (Size * (Px[J] == 0 ? .45 : .095));
            const FVector B = Z * (Size * (Px[J] == 0 ? .095 : .45));
            M.Panel(DialInk, C-A-B, C+A-B, C+A+B, C-A+B, -X);
        }
        Value /= 10;
    }
}

// Each label uses only a few strips in the shared backlight section. The bits
// in each group of three encode one row of the compact instrument alphabet.
void DialLabel(FMesh& M, FVector P, double R, int32 Id)
{
    static constexpr int32 Rpm[]  = {0b110101110101101, 0b110101110100100, 0b101111111101101};
    static constexpr int32 Kmh[]  = {0b101101110101101, 0b101111111101101, 0b001001010100100, 0b101101111101101};
    static constexpr int32 Fuel[] = {0b111100110100100, 0b101101101101111, 0b111100110100111, 0b100100100100111};
    static constexpr int32 Brk[]  = {0b110101110101110, 0b110101110101101, 0b101101110101101};
    static constexpr int32 Tps[]  = {0b111010010010010, 0b110101110100100, 0b111100111001111};
    static constexpr const int32* Labels[] = {Rpm, Kmh, Fuel, Brk, Tps};
    const int32 Length = Id == 1 || Id == 2 ? 4 : 3;
    const double Pitch = R * .042;
    for (int32 I = 0; I < Length; ++I)
    {
        for (int32 J = 0; J < 15; ++J)
        {
            if (!(Labels[Id][I] & (1 << (14 - J)))) continue;
            const FVector C = P + (Y * (I * 4 - (Length * 2 - 1) + J % 3) + Z * (2 - J / 3)) * Pitch;
            const FVector A = Y * (.46 * Pitch), B = Z * (.46 * Pitch);
            M.Panel(DialInk, C-A-B, C+A-B, C+A+B, C-A+B, -X);
        }
    }
}

constexpr double DialSweep = 254 * ApexEarth::kDegToRad;
void DialFace(FMesh& M, FVector P, double R, int32 Max, int32 Divisions, double Redline, int32 Label)
{
    M.Disc(Graphite, P + X * 2.5, Y * (R + .65), Z * (R + .65), 5);
    M.Disc(Rubber, P + X * .4, Y * R, Z * R, 1);
    M.Ring(Alloy, P - X * .25, Y * R, Z * R, .26);
    const int32 Ticks = Divisions * 4;
    for (int32 I = 0; I <= Ticks; ++I)
    {
        const double T = double(I) / Ticks;
        const double Angle = (T - .5) * DialSweep;
        const FVector Radial(0, std::sin(Angle), std::cos(Angle));
        const FVector Tangent(0, std::cos(Angle), -std::sin(Angle));
        const bool Major = I % 4 == 0;
        const FVector Start = P - X * .21 + Radial * (R * (Major ? .75 : .84));
        const FVector End = P - X * .21 + Radial * (R * .92);
        const FVector H = Tangent * (Major ? .11 : .053);
        M.Panel(T >= Redline ? DialRed : DialInk, Start-H, Start+H, End+H, End-H, -X);
        if (Major && Max > 0 && (Max < 100 || I % 8 == 0))
            Numeral(M, P - X * .25 + Radial * (R * .585), (I * Max) / Ticks, R * (Max < 100 ? .082 : .058));
    }
    M.Box(Graphite, P - X * .25 - Z * (R * .59), .2, R * .79, R * .28);
    DialLabel(M, P - X * .41 - Z * (R * .59), R, Label);
    // Move the stationary hub out of each moving needle's draw section.
    M.Disc(Alloy, P - X * .83, Y * .58, Z * .58, .38, 16);
    M.Disc(Graphite, P - X * 1.06, Y * .37, Z * .37, .12, 12);
}

void Interior(const FShape& S, FMesh& M, FVector Eye, FVector Hub, double DashX)
{
    const double W = S.Breadth(0) - 8;
    const double H = S.Sill - 5;
    const double L = S.A - DashX + 5;
    M.Box(Leather, {DashX + L * .5, 0, H - 12}, L, W * 2, 24);
    M.Box(Graphite, {DashX + L * .5, 0, H + 1}, L, W * 2 + 3, 3);
    M.Rod(Leather, {DashX, -W, H}, {DashX, W, H}, 3.5, 18);
    for (int32 I = -53; I <= 53; ++I)
    {
        const FVector C(DashX - 2.55, I * 1.22, H + 2.42);
        const FVector A = Y * .39, B = (X + Z) * .06;
        M.Panel(S.Coupe() ? Red : Graphite, C-A-B, C+A-B, C+A+B, C-A+B, Z-X);
    }
    for (double Side : {-1., 1.})
        for (int32 I = 0; I < 3; ++I)
            M.Box(Rubber, {DashX + 7 + I * 1.3, Side * 35, H + 2.64}, .75, 42 - I * 1.5, .3);
    M.Box(S.Classic() ? Inlay : Graphite, {DashX - .6, 0, H - 8}, 1.5, 2 * W, 8);
    M.Box(Alloy, {DashX - 1.4, 0, H - 12}, .4, 2 * W, .55);
    M.Rod(Graphite, Hub, Hub + X * 25 - Z * 5, 3.3);
    M.Box(Leather, {S.A - 5, 0, 43}, 13, W * 2, 41);
    // A shaped scuttle closes the gap from the dash pad to the bowed glass.
    M.Patch(Leather, 32, 3, [&](double U, double V) {
        const double Across = U * 2 - 1;
        const double Edge = Across * Across;
        const double Top = Blend(S.Deck(S.A), S.Shoulder(S.A), Edge * Edge) + 1.7 * (1 - Edge);
        return FVector(Blend(DashX, S.A, V), Across * Blend(W, S.Breadth(S.A) - 2, V), Blend(H + 2.7, Top, V));
    }, [](double, double) { return Z; });
    // Seats with stitched bolsters and separate head restraints. Keep the eye
    // ahead of the driver's headrest, including when looking to either side.
    for (double Side : {-1., 1.})
    {
        const double SeatY = -Side * Eye.Y;
        const FVector Base(Eye.X + 1, SeatY, 37);
        M.Box(Leather, Base, 47, 46, 11);
        M.Block(Leather, Base + FVector(-21, 0, 28), X * 6, Y * 22, Z * 29 - X * 5);
        M.Block(Graphite, Base + FVector(-15, 0, 28), X * 1.1, Y * 15, Z * 23 - X * 4);
        M.Box(Leather, Base + FVector(-25, 0, 66), 13, 27, 19);
        for (double Edge : {-1., 1.})
        {
            const FVector P = Base + Y * (Edge * 18);
            M.Rod(Graphite, P - X * 11 + Z * 7, P - X * 19 + Z * 51, 5.2, 14);
            M.Rod(S.Coupe() ? Red : Inlay, P - X * 5.9 + Z * 7, P - X * 13.9 + Z * 51, .24);
            M.Rod(Steel, P - X * 25 - Y * (Edge * 11) + Z * 54, P - X * 25 - Y * (Edge * 11) + Z * 61, .84);
        }
        const double DoorX = S.HalfBase - S.RearR - 9;
        M.Patch(Leather, 32, 3, [&](double U, double V) {
            return FVector(Blend(-DoorX, DoorX, U), Side * (W - 3), Blend(17, S.Sill - 4, V));
        }, [&](double, double) { return -Y * Side; });
        M.Box(Graphite, {-10, Side * (W - 4), S.Sill - 16}, 120, 4, 12);
        M.Rod(Alloy, {-65, Side * (W - 4), S.Sill - 8}, {48, Side * (W - 4), S.Sill - 8}, .4);
        M.Box(Alloy, {8, Side * (W - 6), S.Sill - 16}, 14, 2, 2);
        M.Patch(Leather, 36, 2, [&](double U, double V) {
            const double T = Blend(S.D, S.A, U);
            const FVector Inside(T, Side * (W - 3), S.Sill - 4);
            return Inside * (1 - V) + S.Edge(T, Side) * V;
        }, [](double, double) { return Z; });
        M.Rod(Rubber, Hub + X * 5, Hub + FVector(6, Side * 18, 1), .68);
        M.Rod(Graphite, Hub + FVector(6, Side * 12, 1), Hub + FVector(6, Side * 18, 1), 1.5);
        for (double VentY : {W - 9, 19.})
        {
            const FVector P(DashX - 1.6, Side * VentY, H - 7);
            if (S.Coupe())
            {
                M.Disc(Rubber, P, Y * 4.6, Z * 4.6, 1.2);
                M.Ring(Alloy, P - X * .8, Y * 4.6, Z * 4.6, .39);
            }
            else M.Box(Rubber, P, 1.3, 12, 7);
            for (int32 I = -2; I <= 2; ++I) M.Box(Graphite, P - X + Z * (I * 1.25), .7, 8, .49);
        }
    }
    M.Box(Leather, {Eye.X, 0, 30}, 120, 25, 19);
    M.Box(Graphite, {DashX - 3, 0, H - 25}, 12, 28, 35);
    // Satin switch rail and illuminated legends below the primary clocks.
    const double Rail = H - (S.Coupe() ? 35 : 13);
    M.Box(Rubber, {DashX - 9.2, 0, Rail}, .7, 25, 5.4);
    for (int32 I = -2; I <= 2; ++I)
    {
        M.Box(Graphite, {DashX - 9.65, I * 4.75, Rail}, .6, 4.3, 3.9);
        M.Box(I == 0 ? DialRed : DialInk, {DashX - 10, I * 4.75, Rail + .6}, .16, 1.8, .22);
        M.Box(Alloy, {DashX - 10, I * 4.75, Rail - .96}, .2, 3.6, .16);
    }
    for (int32 I = -1; I <= 1; ++I)
    {
        const FVector P(DashX - 10, I * 7.5, H - 23);
        M.Disc(Alloy, P, Y * 3, Z * 3, 2.6);
        M.Disc(Rubber, P - X * 1.4, Y * 2.6, Z * 2.6, 1);
        M.Box(DialInk, P - X * 2 + Z * 1.7, .25, .25, 1.25);
    }
    M.Disc(Graphite, {Eye.X + 30, 0, 40}, X * 8, Y * 7, 4);
    M.Rod(Steel, {Eye.X + 30, 0, 41}, {Eye.X + 27, 0, 57}, 1);
    M.Disc(Leather, {Eye.X + 27, 0, 58}, X * 3.1, Y * 3.1, 5.5);
    // Interior rear-view mirror with a satin insert, not an expensive scene capture.
    const FVector Mirror(S.B + 4, 0, S.Height - 17);
    M.Rod(Graphite, Mirror, Mirror + FVector(7, 0, 9), 1.3);
    M.Box(Rubber, Mirror, 3, 24, 6.4);
    M.Box(Steel, Mirror - X * 1.6, .6, 22.5, 5.3);
}

template <typename T>
T* OptionalAsset(const FString& Folder, const TCHAR* Name)
{
    const FString Package = Folder / Name;
    if (!FPackageName::DoesPackageExist(Package)) return nullptr;
    return LoadObject<T>(nullptr, *(Package + TEXT(".") + Name));
}

UStaticMesh* Imported(const std::string& Id, const TCHAR* Piece)
{
    // A car identifier is a single package segment, never a path supplied by a mod.
    if (Id.empty() || Id.size() > 100 || Id.find_first_not_of("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-") != std::string::npos)
        return nullptr;
    return OptionalAsset<UStaticMesh>(FString(TEXT("/Game/Cars")) / UTF8_TO_TCHAR(Id.c_str()), Piece);
}

// Do not feed external files to the UE asset loader. Only a validated car-pack
// id can select a sidecar; size and content are checked on the same open handle.
bool ReadCatalogCar(const ApexEarth::CarSpec& Spec, ApexEarth::CarMesh& Result)
{
    if (Spec.visualId.empty() || Spec.id.empty() || Spec.id.size() > 48 ||
        Spec.id.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != std::string::npos) return false;
    const FString Name = FString(UTF8_TO_TCHAR(Spec.id.c_str())) + TEXT(".mesh");
    const FString Path = FPaths::Combine(FPaths::ProjectSavedDir(), TEXT("CarPacks"), Name);
    TUniquePtr<FArchive> Reader(IFileManager::Get().CreateFileReader(*Path));
    if (!Reader) return false;
    const int64 Size = Reader->TotalSize();
    if (Size >= 16 && Size <= static_cast<int64>(ApexEarth::CarMesh::kMaxBytes))
    {
        std::vector<uint8_t> Data(static_cast<size_t>(Size));
        Reader->Serialize(Data.data(), Size);
        if (!Reader->IsError() && ApexEarth::DecodeCarMesh(Data, Result)) return true;
    }
    UE_LOG(LogTemp, Warning, TEXT("Invalid car mesh %s; using generated body"), *Name);
    return false;
}

UMaterialInstanceDynamic* CatalogMaterial(APawn* Owner, const ApexEarth::CarMesh& Model)
{
    auto* Parent = OptionalAsset<UMaterialInterface>(TEXT("/Game/Materials"), TEXT("M_Catalog"));
    if (!Parent) return nullptr;
    const int32 Side = static_cast<int32>(Model.atlasSide);
    auto* Texture = UTexture2D::CreateTransient(Side, Side, PF_B8G8R8A8);
    if (!Texture || !Texture->GetPlatformData() || Texture->GetPlatformData()->Mips.Num() == 0) return nullptr;
    auto& Data = Texture->GetPlatformData()->Mips[0].BulkData;
    if (Data.GetBulkDataSize() != static_cast<int64>(Model.bgra.size())) return nullptr;
    void* Pixels = Data.Lock(LOCK_READ_WRITE);
    if (Pixels) FMemory::Memcpy(Pixels, Model.bgra.data(), Model.bgra.size());
    Data.Unlock();
    if (!Pixels) return nullptr;
    Texture->SRGB = true;
    Texture->UpdateResource();
    auto* MID = UMaterialInstanceDynamic::Create(Parent, Owner);
    MID->SetTextureParameterValue(TEXT("Livery"), Texture);
    return MID; // The registered component retains the MID, which retains the texture.
}

void CatalogGeometry(const ApexEarth::CarMesh& Source, double Wheelbase, FMesh& Body, FMesh& Windows)
{
    // Independent section-local indices, including separate cockpit-hideable glass.
    constexpr EFinish Slots[] = {Enamel, Glass, Rubber, Steel, Inlay, Reflector, Stop};
    static_assert(sizeof(Slots) / sizeof(*Slots) == 1 + static_cast<size_t>(ApexEarth::CarMesh::Finish::Taillight));
    auto Section = [&](ApexEarth::CarMesh::Finish Finish) -> FSection& {
        const EFinish Slot = Slots[static_cast<size_t>(Finish)];
        return Slot == Glass ? Windows.Sections[Glass] : Body.Sections[Slot];
    };
    // High-detail imports can exceed 150k triangles. Reserve once per populated
    // section before copying, rather than repeatedly growing large UE arrays.
    int32 VertexCounts[Count]{};
    int32 IndexCounts[Count]{};
    for (const auto& V : Source.vertices) ++VertexCounts[Slots[static_cast<size_t>(V.finish)]];
    for (const auto I : Source.indices) ++IndexCounts[Slots[static_cast<size_t>(Source.vertices[I].finish)]];
    for (EFinish Slot : Slots)
    {
        if (VertexCounts[Slot] == 0) continue;
        FSection& Dest = Slot == Glass ? Windows.Sections[Glass] : Body.Sections[Slot];
        Dest.Points.Reserve(VertexCounts[Slot]);
        Dest.Normals.Reserve(VertexCounts[Slot]);
        Dest.Tangents.Reserve(VertexCounts[Slot]);
        Dest.UV.Reserve(VertexCounts[Slot]);
        Dest.Indices.Reserve(IndexCounts[Slot]);
    }
    std::vector<int32> Local;
    Local.reserve(Source.vertices.size());
    for (const auto& V : Source.vertices)
    {
        FSection& Dest = Section(V.finish);
        Local.push_back(Dest.Points.Num());
        Dest.Vertex(FVector(V.x, V.y, V.z) * Wheelbase, FVector(V.nx, V.ny, V.nz).GetSafeNormal(), V.u, V.v);
    }
    for (size_t I = 0; I < Source.indices.size(); I += 3)
    {
        const auto A = Source.indices[I], B = Source.indices[I + 1], C = Source.indices[I + 2];
        Section(Source.vertices[A].finish).Triangle(Local[A], Local[B], Local[C]);
    }
}

struct FAssembly
{
    APawn* Owner;
    TArray<TWeakObjectPtr<USceneComponent>>& Parts;
    UMaterialInterface* Finishes[Count]{};
    UMaterialInstanceDynamic* BodyPaint = nullptr;
    UMaterialInstanceDynamic* Lit[Count]{};
    bool bBasicPaint = false;

    FAssembly(APawn* InOwner, TArray<TWeakObjectPtr<USceneComponent>>& InParts, FLinearColor Color, const FShape& S)
        : Owner(InOwner), Parts(InParts)
    {
        const FString Folder(TEXT("/Game/Materials"));
        UMaterialInterface* Solid = OptionalAsset<UMaterialInterface>(Folder, TEXT("M_Solid"));
        UMaterialInterface* Paint = OptionalAsset<UMaterialInterface>(Folder, TEXT("M_Paint"));
        UMaterialInterface* Lamp = OptionalAsset<UMaterialInterface>(Folder, TEXT("M_Lamp"));
        UMaterialInterface* Basic = Solid ? nullptr : OptionalAsset<UMaterialInterface>(TEXT("/Engine/BasicShapes"), TEXT("BasicShapeMaterial"));
        auto Material = [&](EFinish Slot, UMaterialInterface* Parent, FLinearColor Tint) {
            if (!Parent) Parent = Solid ? Solid : Basic;
            if (!Parent) return static_cast<UMaterialInstanceDynamic*>(nullptr);
            UMaterialInstanceDynamic* MID = UMaterialInstanceDynamic::Create(Parent, Owner);
            MID->SetVectorParameterValue(Parent == Basic ? TEXT("Color") : TEXT("Tint"), Tint);
            if (Parent == Lamp) Lit[Slot] = MID;
            Finishes[Slot] = MID;
            return MID;
        };
        BodyPaint = Material(Enamel, Paint, Color);
        bBasicPaint = !Paint && !Solid;
        Material(Rubber, Solid, {.008f, .009f, .012f});
        Material(Graphite, Solid, {.047f, .053f, .066f});
        Material(Leather, Solid, {.019f, .021f, .026f});
        Material(Alloy, Paint, {.47f, .48f, .49f});
        Material(Inlay, Solid, {.36f, .25f, .14f});
        Finishes[Steel] = OptionalAsset<UMaterialInterface>(Folder, TEXT("M_Steel"));
        if (!Finishes[Steel]) Finishes[Steel] = Finishes[Alloy];
        Finishes[Glass] = OptionalAsset<UMaterialInterface>(Folder, TEXT("M_Glass"));
        // Trim is reflective only. Never drive daytime accents or the steering
        // stripe with the same emissive channel as the optics and needles.
        Material(Red, Paint, {.54f, .012f, .008f});
        Material(Reflector, Lamp, {.43f, .46f, .49f});
        Material(Beam, Lamp, S.Coupe() ? FLinearColor(.84f, .92f, 1.f) : FLinearColor(1.f, .84f, .62f));
        Material(Amber, Lamp, {.77f, .17f, .009f});
        Material(Running, Lamp, {.54f, .007f, .003f});
        Material(Stop, Lamp, {.65f, .009f, .004f});
        const FLinearColor Ink = S.Coupe() ? FLinearColor(1.f, .50f, .18f) :
                                 S.Classic() ? FLinearColor(.94f, .72f, .38f) :
                                 S.Notch() ? FLinearColor(.57f, .84f, .74f) : FLinearColor(.91f, .94f, 1.f);
        Material(DialInk, Lamp, Ink);
        Material(DialRed, Lamp, {.94f, .05f, .014f});
    }

    void Mount(UMeshComponent* Part, FVector P, FQuat Q, bool bShadows)
    {
        Part->SetupAttachment(Owner->GetRootComponent());
        Part->SetMobility(EComponentMobility::Movable);
        Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Part->SetGenerateOverlapEvents(false);
        Part->SetCanEverAffectNavigation(false);
        Part->SetCastShadow(bShadows);
        Part->SetRelativeLocationAndRotation(P, Q);
        Part->RegisterComponent();
        Parts.Emplace(Part);
    }
    UStaticMeshComponent* Static(UStaticMesh* Asset, FVector P, FQuat Q = FQuat::Identity)
    {
        auto* Part = NewObject<UStaticMeshComponent>(Owner);
        Part->SetStaticMesh(Asset);
        Mount(Part, P, Q, true);
        return Part;
    }
    UProceduralMeshComponent* Bake(const FMesh& Model, FVector P, FQuat Q = FQuat::Identity, bool bShadows = true)
    {
        auto* Part = NewObject<UProceduralMeshComponent>(Owner);
        int32 Index = 0;
        for (int32 I = 0; I < Count; ++I)
        {
            const FSection& S = Model.Sections[I];
            if (S.Indices.Num() == 0) continue;
            Part->CreateMeshSection(Index, S.Points, S.Indices, S.Normals, S.UV, TArray<FColor>(), S.Tangents, false);
            if (Finishes[I]) Part->SetMaterial(Index, Finishes[I]);
            ++Index;
        }
        Mount(Part, P, Q, bShadows);
        return Part;
    }
};

UMaterialInstanceDynamic* DynamicSlot(UStaticMeshComponent* Mesh, FName Slot)
{
    const int32 Index = Mesh->GetMaterialIndex(Slot);
    if (Index == INDEX_NONE || !Mesh->GetMaterial(Index)) return nullptr;
    return Mesh->CreateDynamicMaterialInstance(Index, Mesh->GetMaterial(Index));
}
} // namespace ApexCarArt

void FApexCarVisuals::Build(APawn* Owner, const ApexEarth::CarSpec& Spec, FLinearColor Paint)
{
    using namespace ApexCarArt;
    const float PreviousDarkness = static_cast<float>(std::max(0, LightingLevel)) / 255.f;
    Clear();
    if (!IsValid(Owner) || !Owner->GetRootComponent()) return;
    const FShape S(Spec);
    const FVector Origin((Spec.frontAxleDistM - Spec.rearAxleDistM) * 50, 0, -Spec.cgHeightM * 100);
    const FVector LocalEye(S.EyeX, -S.Width * .44, S.EyeZ);
    const FVector LocalHub = LocalEye + FVector(45, 0, -26);
    Eye = Origin + LocalEye;
    FVector Hub = Origin + LocalHub;
    ColumnRotation = FQuat(Y, 12 * ApexEarth::kDegToRad);
    LockRadians = Spec.defaultSetup.steeringLockDeg * ApexEarth::kDegToRad;
    FAssembly Assembly(Owner, Parts, Paint, S);

    if (UStaticMesh* Exterior = Imported(Spec.id, TEXT("Exterior")))
    {
        auto* Shell = Assembly.Static(Exterior, FVector::ZeroVector);
        if (auto* Tint = DynamicSlot(Shell, TEXT("Paint"))) Paints.Emplace(Tint);
        HeadLamps = DynamicSlot(Shell, TEXT("Headlights"));
        TailLamps = DynamicSlot(Shell, TEXT("TailLights"));
        StopLamps = DynamicSlot(Shell, TEXT("BrakeLights"));
    }
    else
    {
        FMesh Shell, Windows;
        ApexEarth::CarMesh Source;
        const bool bCatalog = ReadCatalogCar(Spec, Source);
        if (bCatalog)
        {
            // External meshes need not share the base preset's driver eye and dash.
            // Switch shells, not camera positions, to keep gameplay sightlines clear.
            FMesh Proxy, DiscardedGlass;
            Hull(S, Proxy, DiscardedGlass);
            auto* InteriorShell = Assembly.Bake(Proxy, Origin);
            InteriorShell->SetVisibility(false);
            CockpitProxy = InteriorShell;
            CatalogGeometry(Source, 2 * S.HalfBase, Shell, Windows);
            if (auto* Livery = CatalogMaterial(Owner, Source))
            {
                Paints.Emplace(Livery);
                Assembly.Finishes[Enamel] = Livery;
            }
            CatalogExterior = Assembly.Bake(Shell, Origin);
            Assembly.Finishes[Enamel] = Assembly.BodyPaint;
        }
        else
        {
            Hull(S, Shell, Windows);
            Fascias(S, Shell);
            Assembly.Bake(Shell, Origin);
        }
        if (Assembly.Finishes[Glass] && Windows.Sections[Glass].Indices.Num() > 0)
            Glazing = Assembly.Bake(Windows, Origin, FQuat::Identity, false);
        bUseBasicPaint = Assembly.bBasicPaint;
        if (Assembly.BodyPaint) Paints.Emplace(Assembly.BodyPaint);
        HeadLamps = Assembly.Lit[Reflector];
        Projectors = Assembly.Lit[Beam];
        Markers = Assembly.Lit[Amber];
        TailLamps = Assembly.Lit[Running];
        StopLamps = Assembly.Lit[Stop];
        if (!bCatalog && S.Coupe())
        {
            FMesh Wing;
            Wing.Box(Enamel, FVector::ZeroVector, 19, 117, 3);
            Wing.Box(Stop, {-9.7, 0, 0}, 1, 48, 1.2);
            for (double Side : {-1., 1.}) Wing.Box(Graphite, {0, Side * 35, -5.5}, 8, 2, 11);
            SpoilerBase = Origin + FVector(S.Rear + 11, 0, S.Tail + 3);
            Spoiler = Assembly.Bake(Wing, SpoilerBase);
        }
    }
    SetPaint(Paint);

    // The side facing the driver is -X. All needles are modelled at twelve
    // o'clock in their own frame. The same sweep drives socket-mounted needles.
    const int32 RpmMax = std::max(8, static_cast<int32>(std::ceil(Spec.revLimiterRpm / 1000.)));
    const int32 SpeedMax = S.Fast() ? 340 : S.Classic() ? 240 : 260;
    Dials[Rpm].Limit = RpmMax * 1000.;
    Dials[Speed].Limit = SpeedMax;
    Dials[Fuel].Limit = std::max(1., Spec.defaultSetup.fuelKg);
    Dials[BrakeTemperature].Limit = 800;
    Dials[Throttle].Limit = 1;
    auto Needle = [&](EDial Dial, FVector P, FQuat Q, double Radius) {
        FMesh Model;
        const FVector Tip = Z * (Radius * .875), Base = -Z * (Radius * .175);
        Model.Panel(DialRed, Base - Y * .17, Base + Y * .17, Tip + Y * .07, Tip - Y * .07, -X);
        PointerLights = Assembly.Lit[DialRed];
        Dials[Dial].Part = Assembly.Bake(Model, P, Q, false);
        Dials[Dial].Base = Q;
    };
    if (UStaticMesh* Cabin = Imported(Spec.id, TEXT("Interior")))
    {
        auto* Trim = Assembly.Static(Cabin, FVector::ZeroVector);
        GaugeLights = DynamicSlot(Trim, TEXT("GaugeLights"));
        if (Trim->DoesSocketExist(TEXT("DriverEye")))
            Eye = Trim->GetSocketTransform(TEXT("DriverEye"), RTS_Component).GetLocation();
        if (Trim->DoesSocketExist(TEXT("SteeringHub")))
        {
            const FTransform Mount = Trim->GetSocketTransform(TEXT("SteeringHub"), RTS_Component);
            Hub = Mount.GetLocation();
            ColumnRotation = Mount.GetRotation();
        }
        auto SocketNeedle = [&](EDial Dial, FName Socket) {
            if (!Trim->DoesSocketExist(Socket)) return;
            const FTransform Mount = Trim->GetSocketTransform(Socket, RTS_Component);
            Needle(Dial, Mount.GetLocation(), Mount.GetRotation(), 6 * Mount.GetScale3D().Z);
        };
        SocketNeedle(Rpm, TEXT("TachNeedle"));
        SocketNeedle(Speed, TEXT("SpeedNeedle"));
    }
    else
    {
        GaugeLights = Assembly.Lit[DialInk];
        FMesh Trim;
        const double DashX = LocalEye.X + 70;
        Interior(S, Trim, LocalEye, LocalHub, DashX);
        auto Gauge = [&](EDial Dial, double Offset, double Rise, double Radius) {
            const FVector P(DashX - 9, LocalEye.Y + Offset, LocalEye.Z - 24 + Rise);
            const int32 Max = Dial == Rpm ? RpmMax : Dial == Speed ? SpeedMax : 0;
            const int32 Steps = Dial == Rpm ? RpmMax : Dial == Speed ? SpeedMax / 20 : 6;
            const double RedAt = Dial == Rpm ? Spec.redlineRpm / Dials[Rpm].Limit : 1.1;
            DialFace(Trim, P, Radius, Max, Steps, RedAt, Dial);
            Needle(Dial, Origin + P - X * .68, FQuat::Identity, Radius);
        };
        if (S.Coupe())
        {
            Gauge(Rpm, 0, 0, 6.5);
            Gauge(Speed, -LocalEye.Y, -9, 11.7);
        }
        else if (S.Fast())
        {
            Gauge(Fuel, -20.6, -1.5, 3.8);
            Gauge(BrakeTemperature, -11.8, -.6, 4.55);
            Gauge(Rpm, 0, 0, 6.6);
            Gauge(Speed, 13, -.5, 5.9);
            Gauge(Throttle, 23.4, -1.6, 3.75);
        }
        else
        {
            Trim.Box(Rubber, {DashX - 2.5, LocalEye.Y, LocalEye.Z - 25}, 7, 47, 19);
            Gauge(Speed, S.Classic() ? 0 : -7.2, 0, 6.65);
            Gauge(Rpm, S.Classic() ? 13.1 : 7.2, 0, 5.9);
            Gauge(Fuel, S.Classic() ? -13 : -19, -.7, 4.25);
            if (S.Notch()) Gauge(BrakeTemperature, 18.6, -.7, 4.25);
        }
        Assembly.Bake(Trim, Origin);
    }
    if (UStaticMesh* Rim = Imported(Spec.id, TEXT("Steering")))
        Steering = Assembly.Static(Rim, Hub, ColumnRotation);
    else
    {
        FMesh RimModel;
        HandWheel(S, RimModel);
        Steering = Assembly.Bake(RimModel, Hub, ColumnRotation);
    }
    SetLighting(PreviousDarkness);
    UStaticMesh* Wheel = Imported(Spec.id, TEXT("Wheel"));
    for (int32 Axle = 0; Axle < 2; ++Axle)
    {
        const double Radius = Axle ? S.RearR : S.FrontR;
        const double Width = Axle ? S.TireR : S.TireF;
        const double Track = 50 * (Axle ? Spec.rearTrackM : Spec.frontTrackM);
        FMesh WheelModel;
        if (!Wheel) RoadWheel(S, WheelModel, Radius, Width);
        for (int32 Side = 0; Side < 2; ++Side)
        {
            const int32 I = 2 * Axle + Side;
            Hubs[I] = Origin + FVector(Axle ? -S.HalfBase : S.HalfBase, Side ? Track : -Track, Radius);
            const FQuat Face = Side ? FQuat::Identity : FQuat(Z, ApexCarArt::Pi);
            if (Wheel)
            {
                auto* Part = Assembly.Static(Wheel, Hubs[I], Face);
                const FVector Extent = Wheel->GetBounds().BoxExtent;
                const double Scale = Radius / std::max(1., std::max(Extent.X, Extent.Z));
                Part->SetRelativeScale3D({Scale, Width * .5 / std::max(1., Extent.Y), Scale});
                Wheels[I] = Part;
            }
            else Wheels[I] = Assembly.Bake(WheelModel, Hubs[I], Face);
        }
    }
}

void FApexCarVisuals::SetPaint(FLinearColor Paint)
{
    if (bPainted && Paint == AppliedPaint) return;
    AppliedPaint = Paint;
    bPainted = true;
    for (const auto& Handle : Paints)
        if (auto* MID = Handle.Get()) MID->SetVectorParameterValue(bUseBasicPaint ? TEXT("Color") : TEXT("Tint"), Paint);
}

void FApexCarVisuals::ApplyBrakeGlow()
{
    if (auto* MID = StopLamps.Get())
        MID->SetScalarParameterValue(TEXT("Glow"), bBraking ? 7.f : .06f + .34f * (LightingLevel / 255.f));
}

void FApexCarVisuals::SetLighting(float Darkness)
{
    if (!std::isfinite(Darkness)) return;
    const int32 Level = static_cast<int32>(std::clamp(Darkness, 0.f, 1.f) * 255.f + .5f);
    if (Level == LightingLevel) return;
    LightingLevel = Level;
    const float T = Level / 255.f;
    auto Light = [T](const TWeakObjectPtr<UMaterialInstanceDynamic>& Handle, float Day, float Night) {
        if (auto* MID = Handle.Get()) MID->SetScalarParameterValue(TEXT("Glow"), Day + T * (Night - Day));
    };
    Light(HeadLamps, .04f, 1.15f);
    Light(Projectors, .12f, 4.25f);
    Light(Markers, .02f, .52f);
    Light(TailLamps, .04f, 1.2f);
    Light(GaugeLights, .18f, 1.05f);
    Light(PointerLights, .27f, 1.6f);
    if (!bBraking) ApplyBrakeGlow();
}

void FApexCarVisuals::Update(const ApexEarth::TelemetryFrame& Frame, bool bCockpit)
{
    using namespace ApexCarArt;
    if (Parts.Num() == 0) return;
    if (bCockpit != bGlassHidden)
    {
        if (auto* Windows = Glazing.Get()) Windows->SetVisibility(!bCockpit);
        if (auto* Exterior = CatalogExterior.Get()) Exterior->SetVisibility(!bCockpit);
        if (auto* Proxy = CockpitProxy.Get()) Proxy->SetVisibility(bCockpit);
        bGlassHidden = bCockpit;
    }
    double AverageTemp = 0;
    for (int32 I = 0; I < 4; ++I)
    {
        const auto& W = Frame.wheels[I];
        AverageTemp += .25 * W.brakeTempC;
        // Transform only the spring's vertical displacement from simulation
        // metres (+Y up). Keep lateral/longitudinal positions at the hardpoints.
        const double Offset = 100 * ApexEarth::InvRotateVec(Frame.quat, W.worldPos - Frame.pos).y - Hubs[I].Z;
        const double Travel = Frame.simTimeS > 0 && std::abs(Offset) < 40 ? Offset : 0.;
        FWheelPose& Last = WheelPoses[I];
        if (std::abs(Travel - Last.Travel) < .005 && std::abs(W.spinAngleRad - Last.Spin) < .0001 &&
            std::abs(W.steerAngleRad - Last.Steer) < .0001 && std::abs(W.camberDeg - Last.Camber) < .001) continue;
        Last = {Travel, W.spinAngleRad, W.steerAngleRad, W.camberDeg};
        if (auto* Wheel = Wheels[I].Get())
        {
            const FVector P = Hubs[I] + Z * Travel;
            const FQuat Face = I % 2 ? FQuat::Identity : FQuat(Z, ApexCarArt::Pi);
            const FQuat Q = FQuat(Z, W.steerAngleRad) * FQuat(X, -W.camberDeg * ApexEarth::kDegToRad)
                          * FQuat(Y, W.spinAngleRad) * Face;
            Wheel->SetRelativeLocationAndRotation(P, Q);
        }
    }
    if (std::abs(Frame.steer - SteeringInput) > .00005)
    {
        SteeringInput = Frame.steer;
        if (auto* Wheel = Steering.Get()) Wheel->SetRelativeRotation(ColumnRotation * FQuat(X, -Frame.steer * LockRadians));
    }
    const double Lift = Ramp(80., 92., Frame.speedKmh);
    if (std::abs(Lift - WingLift) > .0005)
    {
        WingLift = Lift;
        if (auto* Wing = Spoiler.Get())
            Wing->SetRelativeLocationAndRotation(SpoilerBase + FVector(-4, 0, 9) * Lift, FQuat(Y, Lift * .16));
    }
    const double Values[DialCount] = {Frame.rpm, std::abs(Frame.speedKmh), Frame.fuelKg, AverageTemp, Frame.throttle};
    for (int32 I = 0; I < DialCount; ++I)
    {
        FNeedle& D = Dials[I];
        const double T = std::clamp(Values[I] / D.Limit, 0., 1.);
        if (std::abs(D.Fraction - T) < .00025) continue;
        D.Fraction = T;
        if (auto* Pointer = D.Part.Get()) Pointer->SetRelativeRotation(D.Base * FQuat(X, (.5 - T) * DialSweep));
    }
    const bool bPressed = Frame.brake > .035;
    if (bPressed != bBraking)
    {
        bBraking = bPressed;
        ApplyBrakeGlow();
    }
}

void FApexCarVisuals::Clear()
{
    for (const auto& Handle : Parts)
        if (auto* Part = Handle.Get()) Part->DestroyComponent();
    *this = FApexCarVisuals{};
}
