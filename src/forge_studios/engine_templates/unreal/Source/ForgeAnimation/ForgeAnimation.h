#pragma once
#include "CoreMinimal.h"
#include "ForgeAnimation.generated.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"

USTRUCT()
struct FForgeKey
{
    GENERATED_BODY()
    int32 Frame = 0;
    float X = 0.5f, Y = 0.5f, Scale = 1.f, Opacity = 1.f;
};
USTRUCT()
struct FForgeLayer
{
    GENERATED_BODY()
    UPROPERTY() TObjectPtr<UTexture2D> Texture;
    TArray<FForgeKey> Keys;
};
USTRUCT()
struct FForgeShot
{
    GENERATED_BODY()
    int32 Frames = 0;
    UPROPERTY() TArray<FForgeLayer> Layers;
};
UCLASS()
class AForgeAnimationHUD : public AHUD
{
    GENERATED_BODY()
  public:
    virtual void BeginPlay() override;
    virtual void DrawHUD() override;
    virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;

  private:
    UPROPERTY() TArray<FForgeShot> Shots;
    int32 Width = 0, Height = 0, FPS = 0, TotalFrames = 0, FixedFrame = -1;
    double StartSeconds = 0;
    bool CaptureQueued = false;
    FString CapturePath;
    FString RenderDirectory, PendingCapture;
    FDelegateHandle ScreenshotHandle;
    void ScreenshotProcessed();
};
UCLASS()
class AForgeAnimationGameMode : public AGameModeBase
{
    GENERATED_BODY()
  public:
    AForgeAnimationGameMode();
};
