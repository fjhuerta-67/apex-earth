#include "ApexGame.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/Font.h"
#include "GameFramework/GameUserSettings.h"
#include "GameFramework/PlayerController.h"
#include "HAL/IConsoleManager.h"
#include "HAL/PlatformTime.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Misc/ConfigCacheIni.h"

namespace
{
constexpr const TCHAR *Actions[] = {TEXT("Throttle"), TEXT("Brake"),     TEXT("Left"),      TEXT("Right"),
                                    TEXT("Upshift"),  TEXT("Downshift"), TEXT("Handbrake"), TEXT("Clutch")};
constexpr const TCHAR *Skies[] = {TEXT("Day"), TEXT("Golden hour"), TEXT("Moonlight"), TEXT("Wet / mist")};
constexpr const TCHAR *Views[] = {TEXT("Cockpit"), TEXT("Hood"), TEXT("Chase")};
constexpr const TCHAR *Levels[] = {TEXT("Low"), TEXT("Medium"), TEXT("High"), TEXT("Epic"), TEXT("Cinematic")};
constexpr const TCHAR *Pages[] = {TEXT(""),
                                  TEXT("Configuration"),
                                  TEXT("Garage"),
                                  TEXT("Controls"),
                                  TEXT("Advanced video"),
                                  TEXT("Spatial audio"),
                                  TEXT("Road & atmosphere")};
const FLinearColor Navy(.009f, .021f, .048f, .97f), Red(.39f, .012f, .035f, .98f), Gold(1, .66f, .14f),
    White(.92f, .94f, .99f), Muted(.49f, .6f, .74f), Ice(.19f, .85f, .82f);
int32 Wrap(int32 Value, int32 Count)
{
    return Count > 0 ? (Value + Count) % Count : 0;
}
FString OnOff(bool bOn)
{
    return bOn ? TEXT("On") : TEXT("Off");
}
// Centered on smaller monitors; a side panel leaves the car visible for paint selection.
struct FPanel
{
    float S, X, Y, W, Row, Top;
    FPanel(float Width, float Height, bool Side)
    {
        S = FMath::Min(Width / 1280.f, Height / 760.f);
        W = (Side ? 520.f : 720.f) * S;
        X = Side ? 42 * S : (Width - W) * .5f;
        Y = (Height - 642 * S) * .5f;
        Row = 36 * S;
        Top = Y + 90 * S;
    }
};
} // namespace
void AApexDriver::Preferences(bool bSave)
{
    const TCHAR *Section = TEXT("ApexEarth.Driver");
    auto Number = [&](const TCHAR *Name, int32 &N, int32 Min, int32 Max) {
        if (bSave)
            GConfig->SetInt(Section, Name, N, GGameUserSettingsIni);
        else
        {
            GConfig->GetInt(Section, Name, N, GGameUserSettingsIni);
            N = FMath::Clamp(N, Min, Max);
        }
    };
    auto Flag = [&](const TCHAR *Name, bool &V) {
        if (bSave)
            GConfig->SetBool(Section, Name, V, GGameUserSettingsIni);
        else
            GConfig->GetBool(Section, Name, V, GGameUserSettingsIni);
    };
    Number(TEXT("Weather"), WeatherMode, 0, 3);
    Number(TEXT("Camera"), CameraMode, 0, 2);
    Number(TEXT("FieldOfView"), FieldOfView, 55, 110);
    Number(TEXT("Detail"), Detail, 4, 32);
    Number(TEXT("Response"), Response, 25, 200);
    Number(TEXT("Deadzone"), Deadzone, 0, 35);
    Number(TEXT("MasterGain"), MasterGain, 0, 100);
    Number(TEXT("MotorGain"), MotorGain, 0, 100);
    Number(TEXT("RoadGain"), RoadGain, 0, 100);
    Number(TEXT("TunnelMix"), TunnelMix, 0, 100);
    Number(TEXT("AnisotropyLog2"), Anisotropy, 0, 4);
    Number(TEXT("Sharpen"), Sharpen, 0, 50);
    Flag(TEXT("Optics"), bLens);
    Flag(TEXT("VolumetricFog"), bVolumetricFog);
    Number(TEXT("PeakNits"), PeakNits, 500, 2000);
    Number(TEXT("FrameCap"), FrameCap, 30, 240);
    Number(TEXT("RenderScale"), RenderScale, 50, 100);
    Number(TEXT("Graphics"), Graphics, 0, 4);
    Flag(TEXT("VSync"), bVSync);
    Flag(TEXT("HDR"), bHDR);
    Flag(TEXT("SpatialPlugin"), bUseSpatialPlugin);
    Flag(TEXT("HardwareLumen"), bRayTracing);
    Flag(TEXT("Assist"), bSpeedAssist);
    Flag(TEXT("HUD"), bHud);
    FString Current = UTF8_TO_TCHAR(Cars[CarIndex].spec.id.c_str());
    if (bSave)
        GConfig->SetString(Section, TEXT("Car"), *Current, GGameUserSettingsIni);
    else
        GConfig->GetString(Section, TEXT("Car"), Current, GGameUserSettingsIni);
    for (int32 I = 0; I < Paints.Num(); ++I)
    {
        auto &Spec = Cars[I].spec;
        const FString ID = UTF8_TO_TCHAR(Spec.id.c_str());
        if (ID == Current)
            CarIndex = I;
        auto &Setup = Spec.defaultSetup;
        const FString Key = ID + TEXT(".paint");
        FString Color;
        if (bSave)
            GConfig->SetString(Section, *Key, *Paints[I].ToHex(), GGameUserSettingsIni);
        else if (GConfig->GetString(Section, *Key, Color, GGameUserSettingsIni) && Color.Len() == 8)
            Paints[I] = FColor::FromHex(Color);
        Number(*(ID + TEXT(".abs")), Setup.absLevel, 0, 10);
        Number(*(ID + TEXT(".tc")), Setup.tcLevel, 0, 10);
        Flag(*(ID + TEXT(".auto")), Setup.autoShift);
        int32 Bias = FMath::RoundToInt(Setup.brakeBiasFront * 100);
        Number(*(ID + TEXT(".bias")), Bias, 45, 80);
        Setup.brakeBiasFront = Bias / 100.;
    }
    for (int32 I = 0; I < Keys.Num(); ++I)
    {
        FString Name = TEXT("Bind.") + FString(Actions[I]), Key;
        if (bSave)
            GConfig->SetString(Section, *Name, *Keys[I].ToString(), GGameUserSettingsIni);
        else if (GConfig->GetString(Section, *Name, Key, GGameUserSettingsIni))
        {
            const FKey Binding{FName(*Key)};
            if (Binding.IsValid())
                Keys[I] = Binding;
        }
    }
    if (bSave)
    {
        GConfig->Flush(false, GGameUserSettingsIni);
        Notify(TEXT("Driver settings saved"));
    }
}
void AApexDriver::ApplyVideo()
{
    auto *Pref = GEngine ? GEngine->GetGameUserSettings() : nullptr;
    if (!Pref)
        return;
    Pref->SetOverallScalabilityLevel(Graphics);
    Pref->SetResolutionScaleValueEx(static_cast<float>(RenderScale));
    Pref->SetFrameRateLimit(static_cast<float>(FrameCap));
    Pref->SetVSyncEnabled(bVSync);
    Pref->ApplyNonResolutionSettings();
    if (auto* Filter = IConsoleManager::Get().FindConsoleVariable(TEXT("r.MaxAnisotropy")))
        Filter->Set(1 << Anisotropy, ECVF_SetByCode);
    if (auto* Sharp = IConsoleManager::Get().FindConsoleVariable(TEXT("r.Tonemapper.Sharpen")))
        Sharp->Set(Sharpen * .01f, ECVF_SetByCode);
    ApplyOptics();
    Stage.Weather(WeatherMode, bVolumetricFog);
    if (auto *CVar = IConsoleManager::Get().FindConsoleVariable(TEXT("r.Lumen.HardwareRayTracing")))
        CVar->Set(bRayTracing ? 1 : 0, ECVF_SetByCode);
#if PLATFORM_WINDOWS
    if (bHDR || Pref->IsHDREnabled())
    {
        Pref->EnableHDRDisplayOutput(bHDR, PeakNits);
        if (bHDR && !Pref->IsHDREnabled())
        {
            bHDR = false;
            Notify(TEXT("HDR unavailable. Check Windows display settings."));
        }
    }
#endif
}
void AApexDriver::SetPage(EApexPage Next)
{
    if (Next != EApexPage::Closed && Session) {
        Session->Pause();
        Frame = Session->Frame();
    }
    Page = Next;
    Rebinding = -1;
    Cursor = 0;
    if (auto *PC = Cast<APlayerController>(GetController()))
    {
        PC->bShowMouseCursor = Page != EApexPage::Closed;
        if (Page == EApexPage::Closed)
            PC->SetInputMode(FInputModeGameOnly());
        else
        {
            FInputModeGameAndUI InputMode;
            InputMode.SetHideCursorDuringCapture(false).SetLockMouseToViewportBehavior(EMouseLockMode::DoNotLock);
            PC->SetInputMode(InputMode);
        }
    }
    RebuildRows();
}
void AApexDriver::ChangeRow(int32 Delta)
{
    if (!Rows.IsValidIndex(Cursor))
        return;
    // Actions may replace the whole page, so don't invoke through a reference into Rows.
    auto Command = Rows[Cursor].Adjust;
    Command(Delta);
    RebuildRows();
}
void AApexDriver::RebuildRows()
{
    Rows.Reset();
    if (Page == EApexPage::Closed)
        return;
    auto Add = [this](FString Text, FString Value, TFunction<void(int32)> Action) {
        Rows.Add(FApexRow{MoveTemp(Text), MoveTemp(Value), MoveTemp(Action)});
    };
    auto Link = [&](FString Label, EApexPage Next) { Add(Label, TEXT(">"), [this, Next](int32) { SetPage(Next); }); };
    auto Toggle = [&](FString Label, bool &State) {
        Add(Label, OnOff(State), [Ptr = &State](int32) { *Ptr = !*Ptr; });
    };
    auto Step = [&](FString Label, int32 &Field, int32 Low, int32 High, int32 Amount, FString Unit = TEXT("")) {
        Add(Label, FString::FromInt(Field) + Unit, [Ptr = &Field, Low, High, Amount](int32 Direction) {
            *Ptr = FMath::Clamp(*Ptr + Direction * Amount, Low, High);
        });
    };
    auto &Car = Cars[CarIndex].spec;
    auto &Setup = Car.defaultSetup;
    switch (Page)
    {
    case EApexPage::Main:
        Add(PendingRoute == RouteIndex ? TEXT("Drive / resume") : TEXT("Load selected stage"), TEXT("Enter"),
            [this](int32) {
                if (PendingRoute == RouteIndex || LoadStage(PendingRoute))
                    SetPage(EApexPage::Closed);
            });
        Add(TEXT("01   Stage"), Routes.IsValidIndex(PendingRoute) ? Routes[PendingRoute].Name : TEXT("Calibration"),
            [this](int32 D) {
                if (!Routes.IsEmpty())
                    PendingRoute = Wrap(PendingRoute + D, Routes.Num());
            });
        Add(TEXT("02   Plan a road"), TEXT("A  to  B"), [this](int32) { OpenPlanner(); });
        Link(TEXT("03   Garage & paint"), EApexPage::Garage);
        Link(TEXT("04   Controls"), EApexPage::Controls);
        Link(TEXT("05   Road & atmosphere"), EApexPage::World);
        Link(TEXT("06   Advanced video"), EApexPage::Video);
        Link(TEXT("07   Spatial audio"), EApexPage::Sound);
        Add(TEXT("08   Export to Assetto Corsa"), TrackExport ? TEXT("Building track…") : TEXT("Selected stage  /  ZIP"),
            [this](int32) { ExportToAssettoCorsa(); });
        Add(TEXT("Restart this stage"), TEXT("R"), [this](int32) {
            Session->Restart();
            SetPage(EApexPage::Closed);
        });
        Add(TEXT("Save settings"), TEXT(""), [this](int32) {
            ApplyVideo();
            Preferences(true);
        });
        Add(TEXT("Quit to desktop"), TEXT(""), [this](int32) {
            UKismetSystemLibrary::QuitGame(this, Cast<APlayerController>(GetController()), EQuitPreference::Quit,
                                           false);
        });
        break;
    case EApexPage::Garage: {
        Add(TEXT("Car"), UTF8_TO_TCHAR(Car.name.c_str()),
            [this](int32 D) { SelectCar(Wrap(CarIndex + D, static_cast<int32>(Cars.size()))); });
        FColor &Paint = Paints[CarIndex];
        Add(TEXT("Palette"), TEXT("#") + Paint.ToHex().Left(6), [this](int32 D) { CyclePaint(D); });
        auto Channel = [&](FString Label, uint8 &V) {
            Add(Label, FString::FromInt(V), [this, Ptr = &V](int32 D) {
                *Ptr = uint8(FMath::Clamp(static_cast<int>(*Ptr) + D, 0, 255));
                Visuals.SetPaint(FLinearColor::FromSRGBColor(Paints[CarIndex]));
            });
        };
        Channel(TEXT("Red"), Paint.R);
        Channel(TEXT("Green"), Paint.G);
        Channel(TEXT("Blue"), Paint.B);
        Add(TEXT("Transmission"), Setup.autoShift ? TEXT("Automatic") : TEXT("Manual"), [this](int32) {
            auto &S = Cars[CarIndex].spec.defaultSetup;
            S.autoShift = !S.autoShift;
            ApplyAids();
        });
        Add(TEXT("ABS"), FString::FromInt(Setup.absLevel), [this](int32 D) {
            auto &N = Cars[CarIndex].spec.defaultSetup.absLevel;
            N = Wrap(N + D, 11);
            ApplyAids();
        });
        Add(TEXT("Traction control"), FString::FromInt(Setup.tcLevel), [this](int32 D) {
            auto &N = Cars[CarIndex].spec.defaultSetup.tcLevel;
            N = Wrap(N + D, 11);
            ApplyAids();
        });
        Add(TEXT("Front brake bias"), FString::Printf(TEXT("%.0f%%"), Setup.brakeBiasFront * 100), [this](int32 D) {
            auto &Bias = Cars[CarIndex].spec.defaultSetup.brakeBiasFront;
            Bias = FMath::Clamp(Bias + .01 * D, .45, .8);
            ApplyAids();
        });
        break;
    }
    case EApexPage::Controls:
        Toggle(TEXT("Speed-sensitive keyboard steering"), bSpeedAssist);
        Step(TEXT("Steering response"), Response, 25, 200, 5, TEXT("%"));
        Step(TEXT("Stick deadzone"), Deadzone, 0, 35, 1, TEXT("%"));
        for (int32 I = 0; I < Keys.Num(); ++I)
            Add(Actions[I], Rebinding == I ? TEXT("Press a key…") : Keys[I].ToString(),
                [this, I](int32) { Rebinding = I; });
        break;
    case EApexPage::Video:
        Add(TEXT("Quality"), Levels[Graphics], [this](int32 D) { Graphics = Wrap(Graphics + D, 5); });
        Step(TEXT("Render resolution"), RenderScale, 50, 100, 5, TEXT("%"));
        Step(TEXT("Frame limit"), FrameCap, 30, 240, 10, TEXT(" fps"));
        Toggle(TEXT("Vertical sync"), bVSync);
        Toggle(TEXT("Request hardware Lumen"), bRayTracing);
#if PLATFORM_WINDOWS
        Toggle(TEXT("HDR output"), bHDR);
        Step(TEXT("Peak brightness"), PeakNits, 500, 2000, 100, TEXT(" nits"));
#endif
        Step(TEXT("Cockpit horizontal FOV"), FieldOfView, 55, 110, 1, TEXT("°"));
        Toggle(TEXT("Driving HUD"), bHud);
        Add(TEXT("Anisotropic filtering"), FString::FromInt(1 << Anisotropy) + TEXT("x"),
            [this](int32 D) { Anisotropy = Wrap(Anisotropy+D, 5); });
        Step(TEXT("Temporal sharpening"), Sharpen, 0, 50, 5, TEXT("%"));
        Toggle(TEXT("Lens highlights"), bLens);
        Toggle(TEXT("Volumetric mist"), bVolumetricFog);
        Add(TEXT("Apply & save"), TEXT("Enter"), [this](int32) {
            Preferences(true);
            ApplyVideo();
        });
        break;
    case EApexPage::World:
        Add(TEXT("Conditions"), Skies[WeatherMode], [this](int32 D) {
            WeatherMode = Wrap(WeatherMode + D, 4);
            ApplyWeather();
        });
        Add(TEXT("Driver camera"), Views[CameraMode], [this](int32 D) { CameraMode = Wrap(CameraMode + D, 3); });
        Add(TEXT("Live Cesium scenery"), OnOff(bStreaming), [this](int32) {
            if (Package.track.id == "proving-ground")
            {
                Notify(TEXT("Select a real stage first."));
                return;
            }
            const bool Want = !bStreaming;
            if (Stage.Stream(Want, Package, HeightTrim, Detail))
                bStreaming = Want;
            else
                Notify(TEXT("Set APEX_CESIUM_TOKEN and APEX_CESIUM_ASSET_ID before launch."));
        });
        Step(TEXT("Tile error · lower is sharper"), Detail, 4, 32, 2, TEXT(" px"));
        Add(TEXT("Tile height trim"), FString::Printf(TEXT("%+.1f m"), HeightTrim),
            [this](int32 D) { HeightTrim = FMath::Clamp(HeightTrim + D * .5f, -120.f, 120.f); });
        break;
    case EApexPage::Sound:
        Add(TEXT("Spatialization"), bUseSpatialPlugin ? TEXT("Plugin / binaural") : TEXT("Project default"),
            [this](int32) {
                bUseSpatialPlugin = !bUseSpatialPlugin;
                Audio.SetSpatialPlugin(bUseSpatialPlugin);
            });
        Step(TEXT("Master"), MasterGain, 0, 100, 5, TEXT("%"));
        Step(TEXT("Engine & exhaust"), MotorGain, 0, 100, 5, TEXT("%"));
        Step(TEXT("Tires, road & weather"), RoadGain, 0, 100, 5, TEXT("%"));
        Step(TEXT("Tunnel reflections"), TunnelMix, 0, 100, 5, TEXT("%"));
        break;
    default:
        break;
    }
    if (Page != EApexPage::Main)
        Link(TEXT("Back to configuration"), EApexPage::Main);
}
void AApexDriver::MenuInput(APlayerController *PC)
{
    auto Hit = [PC](FKey K) { return PC->WasInputKeyJustPressed(K); };
    if (Rebinding >= 0)
    {
        for (const auto &K : AvailableKeys)
        {
            if (!Hit(K) || K.IsGamepadKey() || K.IsMouseButton())
                continue;
            if (K != EKeys::Escape && K != EKeys::Tab && K != EKeys::BackSpace && K != EKeys::F10 && K != EKeys::V &&
                K != EKeys::P && K != EKeys::R && K != EKeys::C && K != EKeys::LeftBracket &&
                K != EKeys::RightBracket && K != EKeys::Up && K != EKeys::Down && K != EKeys::Left &&
                K != EKeys::Right)
            {
                const int32 Other = Keys.IndexOfByKey(K);
                if (Other != INDEX_NONE)
                    Keys.Swap(Other, Rebinding);
                else
                    Keys[Rebinding] = K;
            }
            else if (K != EKeys::Escape)
                Notify(TEXT("Reserved key"));
            Rebinding = -1;
            RebuildRows();
            break;
        }
        return;
    }
    if (Hit(EKeys::Escape) || Hit(EKeys::F10) || Hit(EKeys::Gamepad_Special_Right) ||
        Hit(EKeys::Gamepad_FaceButton_Right))
    {
        if (Page == EApexPage::Main)
        {
            PendingRoute = RouteIndex;
            SetPage(EApexPage::Closed);
        }
        else
            SetPage(EApexPage::Main);
        return;
    }
    if (Hit(EKeys::Down) || Hit(EKeys::Gamepad_DPad_Down))
        Cursor = Wrap(Cursor + 1, Rows.Num());
    if (Hit(EKeys::Up) || Hit(EKeys::Gamepad_DPad_Up))
        Cursor = Wrap(Cursor - 1, Rows.Num());
    const bool bAdjustable =
        Page == EApexPage::Main
            ? Cursor == 1
            : Cursor < Rows.Num() - 1 && !(Page == EApexPage::Video && Rows[Cursor].Value == TEXT("Enter"));
    if (bAdjustable && (Hit(EKeys::Left) || Hit(EKeys::Gamepad_DPad_Left)))
    {
        ChangeRow(-1);
        return;
    }
    if (Hit(EKeys::Enter) || Hit(EKeys::Gamepad_FaceButton_Bottom) ||
        (bAdjustable && (Hit(EKeys::Right) || Hit(EKeys::Gamepad_DPad_Right))))
    {
        ChangeRow(1);
        return;
    }
    int32 Width, Height;
    float X, Y;
    PC->GetViewportSize(Width, Height);
    if (Width <= 0 || Height <= 0 || !PC->GetMousePosition(X, Y))
        return;
    FPanel Layout(Width, Height, Page == EApexPage::Garage);
    if (Page == EApexPage::Video) Layout.Row=29*Layout.S;
    const int32 Hover = FMath::FloorToInt((Y - Layout.Top) / Layout.Row);
    const bool Click = Hit(EKeys::LeftMouseButton);
    if (Rows.IsValidIndex(Hover) && X >= Layout.X && X <= Layout.X + Layout.W &&
        (Click || !MouseLast.Equals(FVector2D(X, Y), .5)))
    {
        Cursor = Hover;
        if (Click)
            ChangeRow(X < Layout.X + Layout.W * .17f ? -1 : 1);
    }
    MouseLast = FVector2D(X, Y);
}

void AApexHUD::DrawHUD()
{
    Super::DrawHUD();
    auto *D = PlayerOwner ? Cast<AApexDriver>(PlayerOwner->GetPawn()) : nullptr;
    if (!D || !Canvas || !D->Session || !GEngine || Canvas->SizeX < 1 || Canvas->SizeY < 1)
        return;
    const float W = static_cast<float>(Canvas->SizeX), H = static_cast<float>(Canvas->SizeY);
    bool Garage = D->Page == EApexPage::Garage;
    FPanel P(W, H, Garage);
    if (D->Page == EApexPage::Video) P.Row=29*P.S;
    const float S = P.S;
    const auto &F = D->Frame;
    auto Text = [&](const FString& T, FLinearColor C, float X, float Y, float Size, float MaxWidth, bool Right = false) {
        UFont *Font = GEngine->GetMediumFont();
        float Tw = 0, Th = 0;
        GetTextSize(T, Tw, Th, Font, 1.f);
        float Scale = FMath::Min(Size * S / FMath::Max(1.f, Th), MaxWidth / FMath::Max(1.f, Tw));
        DrawText(T, C, Right ? X - Tw * Scale : X, Y, Font, Scale, false);
    };
    // Leave the bottom edge free for the plugin's live data credits at all times.
    if (D->Page != EApexPage::Closed && !D->Planner)
    {
        DrawRect(FLinearColor(0, .01f, .025f, Garage ? .15f : .52f), 0, 0, W, H - 52 * S);
        DrawRect(Gold, P.X - 2 * S, P.Y - 2 * S, P.W + 4 * S, 646 * S);
        DrawRect(Navy, P.X, P.Y, P.W, 642 * S);
        DrawRect(Red, P.X, P.Y, P.W, 60 * S);
        DrawRect(Gold, P.X, P.Y + 60 * S, P.W, 2 * S);
        Text(TEXT("APEX EARTH   /   ") + FString(Pages[static_cast<int>(D->Page)]), White, P.X + 25 * S, P.Y + 15 * S,
             28, P.W - 50 * S);
        for (int32 I = 0; I < D->Rows.Num(); ++I)
        {
            const float Y = P.Top + P.Row * I;
            const bool Focus = I == D->Cursor;
            if (Focus)
            {
                DrawRect(FLinearColor(.08f, .155f, .24f), P.X + 12 * S, Y, P.W - 24 * S, P.Row);
                DrawRect(Gold, P.X + 12 * S, Y, 4 * S, P.Row);
            }
            const auto &Row = D->Rows[I];
            Text(Row.Label, Focus ? Gold : White, P.X + 29 * S, Y + 7 * S, 20,
                 Row.Value.IsEmpty() ? P.W - 60 * S : P.W * .54f);
            Text(Row.Value, Focus ? Gold : Ice, P.X + P.W - 28 * S, Y + 7 * S, 19, P.W * .38f, true);
        }
        const auto &Spec = D->Cars[D->CarIndex].spec;
        if (Garage)
        {
            DrawRect(FLinearColor::FromSRGBColor(D->Paints[D->CarIndex]), P.X + 26 * S, P.Y + 460 * S, P.W - 52 * S,
                     20 * S);
            Text(UTF8_TO_TCHAR(Spec.subtitle.c_str()), Muted, P.X + 26 * S, P.Y + 499 * S, 17, P.W - 52 * S);
        }
        else
        {
            Text(UTF8_TO_TCHAR(Spec.name.c_str()), White, P.X + 26 * S, P.Y + 532 * S, 20, P.W - 52 * S);
        }
        FString Foot = D->Stage.StreamingStatus();
        if (D->Page == EApexPage::Sound)
            Foot = TEXT("Spatial emitters · installed audio renderer controls output format");
        if (D->Page == EApexPage::World)
            Foot += TEXT("   /   Online scenery may incur charges");
        if (D->Page == EApexPage::Garage)
            Foot = TEXT("Selecting a different car restarts the stage");
        if (D->Page == EApexPage::Controls)
            Foot = TEXT("Enter to rebind  /  Esc cancels  /  triggers + left stick for gamepad");
        if (D->Page == EApexPage::Video)
            Foot = TEXT("Apply before leaving  /  hardware features depend on device support");
        Text(Foot, Ice, P.X + 26 * S, P.Y + 567 * S, 17, P.W - 52 * S);
        DrawRect(FLinearColor(.05f, .09f, .15f), P.X, P.Y + 598 * S, P.W, 44 * S);
        Text(TEXT("Up / Down   Select      Left / Right   Adjust      Enter   Choose      Esc   Back"), Muted,
             P.X + 26 * S, P.Y + 610 * S, 17, P.W - 52 * S);
    }
    else if (!D->Planner && !D->bPhoto)
    {
        if (D->bHud)
        {
            DrawRect(Navy, 32 * S, 30 * S, 615 * S, 75 * S);
            DrawRect(Gold, 32 * S, 30 * S, 5 * S, 75 * S);
            Text(D->Guidance(), White, 52 * S, 41 * S, 22, 575 * S);
            Text(FString::Printf(TEXT("%.2f / %.2f km     %05.1f s     %s     F10  Settings"), F.trackS / 1000.,
                                 D->Package.track.lengthM / 1000., F.runTimeS, Skies[D->WeatherMode]),
                 Ice, 52 * S, 73 * S, 16, 575 * S);
            DrawRect(Navy, W - 327 * S, H - 185 * S, 295 * S, 111 * S);
            DrawRect(Red, W - 316 * S, H - 175 * S, 273 * S, 6 * S);
            DrawRect(Gold, W - 316 * S, H - 175 * S,
                     273 * S * float(FMath::Clamp(F.rpm / D->Cars[D->CarIndex].spec.redlineRpm, 0., 1.)), 6 * S);
            Text(FString::Printf(TEXT("%03d"), FMath::RoundToInt(F.speedKmh)), White, W - 309 * S, H - 165 * S, 52,
                 117 * S);
            Text(FString::Printf(TEXT("km/h   %s"), F.gear < 0 ? TEXT("R") : *FString::FromInt(F.gear)), Gold,
                 W - 170 * S, H - 151 * S, 28, 120 * S);
            Text(FString::Printf(TEXT("%4.0f RPM     %s  %s  %s"), F.rpm, F.absActive ? TEXT("ABS") : TEXT(""),
                                 F.tcActive ? TEXT("TC") : TEXT(""), F.offTrack ? TEXT("OFF ROAD") : TEXT("")),
                 Ice, W - 305 * S, H - 105 * S, 18, 260 * S);
        }
        if (FMath::Max(0., 3. - F.simTimeS) > 0 || F.finished || F.simTimeS < 3.65)
        {
            FString Caption = F.finished ? FString::Printf(TEXT("Finish   %.3f s   /   R to restart"), F.runTimeS)
                              : FMath::Max(0., 3. - F.simTimeS) > 0
                                  ? FString::Printf(TEXT("Launch   %d"), int32(FMath::CeilToInt(FMath::Max(0., 3. - F.simTimeS))))
                                  : TEXT("GO");
            DrawRect(Navy, W * .5f - 178 * S, H * .2f, 356 * S, 55 * S);
            Text(Caption, Gold, W * .5f - 144 * S, H * .2f + 12 * S, 28, 288 * S);
        }
    }
    if (!D->Planner && D->NoticeUntil > FPlatformTime::Seconds())
    {
        DrawRect(Navy, 25 * S, H - 68 * S, 720 * S, 32 * S);
        Text(D->Notice, Gold, 34 * S, H - 62 * S, 17, 700 * S);
    }
    const float CreditY = D->bStreaming ? 6 * S : H - 29 * S;
    Text(TEXT("Stage: © OpenStreetMap contributors · OpenFreeMap · elevation: Terrarium"), White, 14 * S, CreditY, 14,
         W * .62f);
}
