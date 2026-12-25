#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "Interfaces/IHttpRequest.h"
#include "Widgets/SCompoundWidget.h"

// Owns one request at a time. Discard a stale callback after cancellation or destruction.
class SApexRoutePlanner final : public SCompoundWidget
{
public:
    SLATE_BEGIN_ARGS(SApexRoutePlanner) {}
        SLATE_ARGUMENT(FString, Endpoint)
        SLATE_EVENT(FSimpleDelegate, OnBack)
        SLATE_EVENT(FSimpleDelegate, OnReady)
    SLATE_END_ARGS()
    void Construct(const FArguments& Args);
    virtual ~SApexRoutePlanner() override;
    void Cancel();
    FString ReadyPath;
    FString ReadyName;
private:
    using FJson = TSharedPtr<FJsonObject>;
    using FValues = TArray<TSharedPtr<FJsonValue>>;
    void Search(int32 Slot);
    void Preview();
    void Compile(FJson Candidate);
    void FetchPart(const FString& Part);
    void Send(FString RelativePath, FJson Body, TFunction<void(const FHttpResponsePtr&)> Handler);
    void Show(const FString& Text);
    void AddChoice(const FString& Label, TFunction<void()> Pick);
    FJson Waypoints() const;
    TSharedPtr<class SEditableTextBox> Inputs[2];
    TSharedPtr<class SVerticalBox> Choices;
    TSharedPtr<class STextBlock> Status;
    TOptional<FVector2D> Locations[2];
    FHttpRequestPtr Pending;
    FString Endpoint;
    FString StageID;
    FSimpleDelegate Back;
    FSimpleDelegate Ready;
};
