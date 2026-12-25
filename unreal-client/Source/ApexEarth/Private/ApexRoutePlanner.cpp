#include "ApexRoutePlanner.h"

#include "GenericPlatform/GenericPlatformHttp.h"
#include "HttpModule.h"
#include "HAL/FileManager.h"
#include "Interfaces/IHttpResponse.h"
#include "Misc/FileHelper.h"
#include "Misc/Guid.h"
#include "Misc/Paths.h"
#include "Serialization/JsonSerializer.h"
#include "Widgets/Input/SButton.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "Widgets/Layout/SBorder.h"
#include "Widgets/Layout/SBox.h"
#include "Widgets/Layout/SScrollBox.h"
#include "Widgets/SBoxPanel.h"
#include "Widgets/Text/STextBlock.h"

namespace {
FText Words(const FString& Text) { return FText::FromString(Text); }
bool ValidStage(const FString& ID) {
    if (ID.IsEmpty() || ID.Len() > 80) return false;
    for (TCHAR C : ID) if (!(C >= 'a' && C <= 'z') && !(C >= '0' && C <= '9') && C != '-') return false;
    return true;
}
}

void SApexRoutePlanner::Construct(const FArguments& Args) {
    Endpoint = Args._Endpoint;
    Back = Args._OnBack;
    Ready = Args._OnReady;
    auto Form = SNew(SVerticalBox);
    Form->AddSlot().AutoHeight().Padding(0,8)[SNew(STextBlock).Text(Words(TEXT("APEX EARTH   /   PLAN A ROAD")))
        .ColorAndOpacity(FLinearColor(1,0.74,0.27))];
    Form->AddSlot().AutoHeight().Padding(0,6)[SNew(STextBlock).AutoWrapText(true).Text(Words(
        TEXT("Search a place or confirm coordinates as latitude, longitude. Choose each endpoint, then preview stages up to 120 km. Online requests use the track compiler and open map providers.")))];
    for (int32 I=0; I<2; ++I) {
        Form->AddSlot().AutoHeight().Padding(0,5)[SNew(SHorizontalBox)
            +SHorizontalBox::Slot().FillWidth(1)[SAssignNew(Inputs[I],SEditableTextBox)
                .HintText(Words(I ? TEXT("B   /   Destination") : TEXT("A   /   Starting point")))
                .OnTextChanged_Lambda([this,I](const FText&) {
                    Locations[I].Reset();
                    if (Choices) Choices->ClearChildren();
                })
                .OnTextCommitted_Lambda([this,I](const FText&, ETextCommit::Type Reason) {
                    if (Reason==ETextCommit::OnEnter && !Pending) Search(I);
                })]
            +SHorizontalBox::Slot().AutoWidth().Padding(8,0)[SNew(SButton)
                .Text(Words(I ? TEXT("Find B") : TEXT("Find A")))
                .OnClicked_Lambda([this,I]() { Search(I); return FReply::Handled(); })]];
    }
    Form->AddSlot().AutoHeight().Padding(0,8)[SNew(SButton).HAlign(HAlign_Center)
        .Text(Words(TEXT("Preview routes"))).OnClicked_Lambda([this]() { Preview(); return FReply::Handled(); })];
    Form->AddSlot().AutoHeight().Padding(0,8)[SAssignNew(Status,STextBlock).AutoWrapText(true)];
    Form->AddSlot().AutoHeight()[SAssignNew(Choices,SVerticalBox)];
    ChildSlot.HAlign(HAlign_Center).VAlign(VAlign_Center)[SNew(SBox).WidthOverride(630).HeightOverride(438)
        [SNew(SBorder).Padding(18).BorderBackgroundColor(FLinearColor(0.04,0.09,0.17,1))
        [SNew(SVerticalBox)
        +SVerticalBox::Slot().FillHeight(1)[SNew(SScrollBox)+SScrollBox::Slot()[Form]]
        +SVerticalBox::Slot().AutoHeight().Padding(0,8)[SNew(SButton).Text(Words(TEXT("Back to garage")))
            .OnClicked_Lambda([this]() { Cancel(); Back.ExecuteIfBound(); return FReply::Handled(); })]]]];
    Show(TEXT("Local stages work offline. To plan a new one, start the included compiler."));
}

SApexRoutePlanner::~SApexRoutePlanner() { Cancel(); }
void SApexRoutePlanner::Cancel() {
    if (Pending) {
        Pending->OnProcessRequestComplete().Unbind();
        Pending->CancelRequest();
        Pending.Reset();
    }
}
void SApexRoutePlanner::Show(const FString& Text) { Status->SetText(Words(Text)); }
void SApexRoutePlanner::AddChoice(const FString& Label, TFunction<void()> Pick) {
    Choices->AddSlot().AutoHeight().Padding(0,3)[SNew(SButton).ContentPadding(8)
        .OnClicked_Lambda([Pick]() { Pick(); return FReply::Handled(); })
        [SNew(STextBlock).Text(Words(Label)).AutoWrapText(true)]];
}
void SApexRoutePlanner::Send(FString Path, FJson Body, TFunction<void(const FHttpResponsePtr&)> Handler) {
    if (Pending) return;
    for (auto& Box : Inputs) Box->SetIsReadOnly(true);
    Pending = FHttpModule::Get().CreateRequest();
    Pending->SetURL(Endpoint + Path);
    Pending->SetVerb(Body ? TEXT("POST") : TEXT("GET"));
    Pending->SetTimeout(240.f);
    if (Body) {
        FString Payload;
        FJsonSerializer::Serialize(Body.ToSharedRef(), TJsonWriterFactory<>::Create(&Payload));
        Pending->SetHeader(TEXT("Content-Type"), TEXT("application/json"));
        Pending->SetContentAsString(Payload);
    }
    Pending->OnProcessRequestComplete().BindLambda([Weak=TWeakPtr<SApexRoutePlanner>(SharedThis(this)), Handler]
        (FHttpRequestPtr Request, FHttpResponsePtr Response, bool bOK) {
        auto Self=Weak.Pin();
        if (!Self || Self->Pending!=Request) return;
        Self->Pending.Reset();
        for (auto& Box : Self->Inputs) Box->SetIsReadOnly(false);
        if (!bOK || !Response) { Self->Show(TEXT("Compiler unavailable. Check the local service and retry.")); return; }
        if (Response->GetResponseCode()!=200) {
            TSharedPtr<FJsonObject> Details;
            FString Message;
            if (FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Response->GetContentAsString()),Details) && Details)
                Details->TryGetStringField(TEXT("detail"),Message);
            Self->Show(FString::Printf(TEXT("Request failed (%d). %s"),Response->GetResponseCode(),*Message.Left(200)));
            return;
        }
        Handler(Response);
    });
    // Hold a strong reference across synchronous request failures.
    const auto Start = Pending;
    if (!Start->ProcessRequest() && Pending == Start) {
        Cancel();
        for (auto& Box : Inputs) Box->SetIsReadOnly(false);
        Show(TEXT("Could not start request."));
    }
}

void SApexRoutePlanner::Search(int32 Slot) {
    if (Pending) return;
    Choices->ClearChildren();
    Locations[Slot].Reset();
    const FString Query = Inputs[Slot]->GetText().ToString().TrimStartAndEnd();
    if (Query.Len()<2 || Query.Len()>120) { Show(TEXT("Enter 2 to 120 characters.")); return; }
    auto SetPlace = [this,Slot](FString Name, double Lat, double Lon) {
        Inputs[Slot]->SetText(Words(Name));
        Locations[Slot]=FVector2D(Lat,Lon);
        Choices->ClearChildren();
        Show(FString::Printf(TEXT("%s fixed at %.5f, %.5f. %s"), Slot?TEXT("B"):TEXT("A"), Lat,Lon,
                Locations[0] && Locations[1] ? TEXT("Preview routes to continue.") : TEXT("Choose the other endpoint.")));
    };
    FString A,B;
    if (Query.Split(TEXT(","),&A,&B) && A.TrimStartAndEnd().IsNumeric() && B.TrimStartAndEnd().IsNumeric()) {
        double Lat=FCString::Atod(*A), Lon=FCString::Atod(*B);
        if (FMath::Abs(Lat)>85 || FMath::Abs(Lon)>180) { Show(TEXT("Coordinates outside map limits.")); return; }
        SetPlace(Query,Lat,Lon);
        return;
    }
    Show(TEXT("Looking for places…"));
    Send(TEXT("/api/search?q=")+FGenericPlatformHttp::UrlEncode(Query), nullptr, [this,SetPlace](const FHttpResponsePtr& Response) {
        FValues Rows;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Response->GetContentAsString()),Rows)) {
            Show(TEXT("Unexpected search response.")); return;
        }
        Show(TEXT("No matches. Try a town and street or use coordinates."));
        for (const auto& Row: Rows) {
            if (!Row || Row->Type!=EJson::Object) continue;
            auto Obj=Row->AsObject();
            double Lat,Lon; FString Name;
            if (!Obj->TryGetNumberField(TEXT("lat"),Lat) || !Obj->TryGetNumberField(TEXT("lon"),Lon) ||
                !Obj->TryGetStringField(TEXT("name"),Name)) continue;
            AddChoice(Name,[SetPlace,Name,Lat,Lon]() { SetPlace(Name,Lat,Lon); });
            Show(TEXT("Select a match:"));
        }
    });
}
SApexRoutePlanner::FJson SApexRoutePlanner::Waypoints() const {
    FJson Body=MakeShared<FJsonObject>();
    FValues Points;
    for (const auto& P:Locations) {
        FValues Pair{MakeShared<FJsonValueNumber>(P->X),MakeShared<FJsonValueNumber>(P->Y)};
        Points.Add(MakeShared<FJsonValueArray>(Pair));
    }
    Body->SetArrayField(TEXT("waypoints"),Points);
    return Body;
}
void SApexRoutePlanner::Preview() {
    if (Pending) return;
    if (!Locations[0] || !Locations[1]) { Show(TEXT("Confirm A and B with Find before previewing.")); return; }
    Choices->ClearChildren();
    Show(TEXT("Checking route alternatives…"));
    Send(TEXT("/api/routes/preview"),Waypoints(),[this](const FHttpResponsePtr& Response) {
        FJson Data;
        const FValues* Candidates=nullptr;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Response->GetContentAsString()),Data) || !Data ||
            !Data->TryGetArrayField(TEXT("candidates"), Candidates) || Candidates->IsEmpty()) {
            Show(TEXT("No route found. Move the pins closer to a drivable road.")); return;
        }
        Show(TEXT("Pick a route to compile. Keep this window open while terrain and scenery load."));
        bool bFound=false;
        for (const auto& Item:*Candidates) {
            if (!Item || Item->Type!=EJson::Object) continue;
            auto Candidate=Item->AsObject();
            FString Name,Tag; double Km=0, Bends=0;
            Candidate->TryGetStringField(TEXT("primaryRoad"),Name);
            Candidate->TryGetStringField(TEXT("tag"),Tag);
            Candidate->TryGetNumberField(TEXT("estBends"),Bends);
            if (!Candidate->TryGetNumberField(TEXT("lengthKm"),Km) || Km>120 || Km<0.25) continue;
            bFound=true;
            AddChoice(FString::Printf(TEXT("%s  /  %s     %.1f km   ·   %.0f bends"),*Tag,*Name,Km,Bends),
                [this,Candidate]() { Compile(Candidate); });
        }
        if (!bFound) Show(TEXT("No stage within 0.25–120 km. Try a shorter section."));
    });
}
void SApexRoutePlanner::Compile(FJson Candidate) {
    if (Pending || !Locations[0] || !Locations[1]) return;
    auto Body=Waypoints();
    for (const auto* Key : {TEXT("encodedPolylines"),TEXT("maneuvers"),TEXT("avoidHighways")})
        if (Candidate->HasField(Key)) Body->SetField(Key,Candidate->TryGetField(Key));
    // The direct fallback has no polyline. The route provider must identify its exact cached geometry instead.
    FString FallbackKey;
    if (Candidate->TryGetStringField(TEXT("fallbackKey"),FallbackKey)) Body->SetStringField(TEXT("fallbackKey"),FallbackKey);
    Body->SetBoolField(TEXT("requireSelectedPath"),true);
    Show(TEXT("Compiling the road, elevation, bends and scenery…"));
    Send(TEXT("/api/compile"),Body,[this](const FHttpResponsePtr& Response) {
        FJson Data;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Response->GetContentAsString()),Data) || !Data ||
            !Data->TryGetStringField(TEXT("id"),StageID) || !ValidStage(StageID) || !Data->TryGetStringField(TEXT("name"),ReadyName)) {
            Show(TEXT("Bad compiler response.")); return;
        }
        // Each download gets a new directory. Write meta last as the completion marker.
        ReadyPath=FPaths::ConvertRelativePathToFull(FPaths::Combine(FPaths::ProjectSavedDir(),TEXT("Tracks"),
            FGuid::NewGuid().ToString(EGuidFormats::Digits)));
        if (!IFileManager::Get().MakeDirectory(*ReadyPath,true)) { Show(TEXT("Cannot create track directory.")); return; }
        FetchPart(TEXT("spline.bin"));
    });
}
void SApexRoutePlanner::FetchPart(const FString& Part) {
    Show(TEXT("Loading ")+Part+TEXT("…"));
    Send(TEXT("/api/tracks/")+StageID+TEXT("/")+Part,nullptr,[this,Part](const FHttpResponsePtr& Response) {
        const auto& Bytes=Response->GetContent();
        if (Bytes.Num()<2 || Bytes.Num()>128*1024*1024 || !FFileHelper::SaveArrayToFile(Bytes,*FPaths::Combine(ReadyPath,Part))) {
            Show(TEXT("Unable to save the compiled stage. Check free space.")); return;
        }
        if (Part==TEXT("spline.bin")) FetchPart(TEXT("terrain.bin"));
        else if (Part==TEXT("terrain.bin")) FetchPart(TEXT("meta.json"));
        else Ready.ExecuteIfBound();
    });
}
