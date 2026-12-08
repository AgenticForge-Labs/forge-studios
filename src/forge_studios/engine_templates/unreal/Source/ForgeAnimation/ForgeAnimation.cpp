#include "ForgeAnimation.h"
#include "CanvasItem.h"
#include "Engine/Canvas.h"
#include "Engine/Texture2D.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformTime.h"
#include "IImageWrapper.h"
#include "IImageWrapperModule.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "RenderingThread.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "TextureResource.h"
#include "UnrealClient.h"

IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, ForgeAnimation, "ForgeAnimation");
AForgeAnimationGameMode::AForgeAnimationGameMode()
{
    HUDClass = AForgeAnimationHUD::StaticClass();
}

void AForgeAnimationHUD::BeginPlay()
{
    Super::BeginPlay();
    FParse::Value(FCommandLine::Get(), TEXT("ForgeRender="), RenderDirectory);
    FString Data;
    const FString Root = FPaths::ProjectDir();
    TSharedPtr<FJsonObject> Json;
    if (!FFileHelper::LoadFileToString(Data, *(Root / TEXT("animation.json"))) ||
        !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Data), Json) || !Json.IsValid())
    {
        UE_LOG(LogTemp, Error, TEXT("Cannot read animation.json"));
        if (!RenderDirectory.IsEmpty())
            FPlatformMisc::RequestExitWithStatus(true, 1);
        return;
    }
    Width = Json->GetIntegerField(TEXT("width"));
    Height = Json->GetIntegerField(TEXT("height"));
    FPS = Json->GetIntegerField(TEXT("fps"));
    IImageWrapperModule &Images =
        FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
    for (const auto &ShotValue : Json->GetArrayField(TEXT("shots")))
    {
        auto ShotJson = ShotValue->AsObject();
        FForgeShot Shot;
        Shot.Frames = ShotJson->GetIntegerField(TEXT("frames"));
        for (const auto &LayerValue : ShotJson->GetArrayField(TEXT("layers")))
        {
            auto LayerJson = LayerValue->AsObject();
            FForgeLayer Layer;
            const FString Relative = LayerJson->GetStringField(TEXT("file"));
            FString Full = FPaths::ConvertRelativePathToFull(Root / Relative);
            FString RootFull = FPaths::ConvertRelativePathToFull(Root);
            if (!FPaths::IsUnderDirectory(Full, RootFull))
            {
                UE_LOG(LogTemp, Error, TEXT("Media path escapes bundle: %s"), *Relative);
                if (!RenderDirectory.IsEmpty())
                    FPlatformMisc::RequestExitWithStatus(true, 1);
                return;
            }
            TArray<uint8> Encoded;
            if (!FFileHelper::LoadFileToArray(Encoded, *Full))
            {
                UE_LOG(LogTemp, Error, TEXT("Cannot read media: %s"), *Full);
                if (!RenderDirectory.IsEmpty())
                    FPlatformMisc::RequestExitWithStatus(true, 1);
                return;
            }
            TSharedPtr<IImageWrapper> Image = Images.CreateImageWrapper(EImageFormat::PNG);
            TArray64<uint8> Raw;
            if (!Image.IsValid() || !Image->SetCompressed(Encoded.GetData(), Encoded.Num()) ||
                !Image->GetRaw(ERGBFormat::BGRA, 8, Raw))
            {
                UE_LOG(LogTemp, Error, TEXT("Cannot decode PNG: %s"), *Full);
                if (!RenderDirectory.IsEmpty())
                    FPlatformMisc::RequestExitWithStatus(true, 1);
                return;
            }
            Layer.Texture = UTexture2D::CreateTransient(Image->GetWidth(), Image->GetHeight(), PF_B8G8R8A8);
            void *Dest = Layer.Texture->GetPlatformData()->Mips[0].BulkData.Lock(LOCK_READ_WRITE);
            FMemory::Memcpy(Dest, Raw.GetData(), Raw.Num());
            Layer.Texture->GetPlatformData()->Mips[0].BulkData.Unlock();
            Layer.Texture->SRGB = true;
            Layer.Texture->UpdateResource();
            for (const auto &KeyValue : LayerJson->GetArrayField(TEXT("keyframes")))
            {
                auto K = KeyValue->AsObject();
                FForgeKey Key;
                Key.Frame = K->GetIntegerField(TEXT("frame"));
                Key.X = K->GetNumberField(TEXT("x"));
                Key.Y = K->GetNumberField(TEXT("y"));
                Key.Scale = K->GetNumberField(TEXT("scale"));
                Key.Opacity = K->GetNumberField(TEXT("opacity"));
                Layer.Keys.Add(Key);
            }
            Shot.Layers.Add(MoveTemp(Layer));
        }
        TotalFrames += Shot.Frames;
        Shots.Add(MoveTemp(Shot));
    }
    FParse::Value(FCommandLine::Get(), TEXT("ForgeFrame="), FixedFrame);
    FParse::Value(FCommandLine::Get(), TEXT("ForgeCapture="), CapturePath);
    if (!RenderDirectory.IsEmpty())
    {
        RenderDirectory = FPaths::ConvertRelativePathToFull(RenderDirectory);
        if (!IFileManager::Get().MakeDirectory(*RenderDirectory, true))
        {
            UE_LOG(LogTemp, Error, TEXT("Cannot create render directory: %s"), *RenderDirectory);
            FPlatformMisc::RequestExitWithStatus(true, 1);
            return;
        }
        FixedFrame = 0;
        ScreenshotHandle = FScreenshotRequest::OnScreenshotRequestProcessed().AddUObject(
            this, &AForgeAnimationHUD::ScreenshotProcessed);
    }
    if (Width <= 0 || Height <= 0 || FPS <= 0 || TotalFrames <= 0 || FixedFrame >= TotalFrames ||
        FixedFrame < -1)
    {
        UE_LOG(LogTemp, Error, TEXT("Invalid animation dimensions, fps, or frame"));
        Shots.Empty();
        if (!RenderDirectory.IsEmpty())
            FPlatformMisc::RequestExitWithStatus(true, 1);
    }
    // Wait for transient texture uploads before the first screenshot.
    FlushRenderingCommands();
    StartSeconds = FPlatformTime::Seconds();
}

void AForgeAnimationHUD::DrawHUD()
{
    Super::DrawHUD();
    if (!Canvas || Shots.IsEmpty())
        return;
    FCanvasTileItem Black(FVector2D::ZeroVector, FVector2D(Canvas->ClipX, Canvas->ClipY),
                          FLinearColor::Black);
    Black.BlendMode = SE_BLEND_Opaque;
    Canvas->DrawItem(Black);
    int32 Frame = FixedFrame >= 0
                      ? FixedFrame
                      : FMath::Min(TotalFrames - 1, int32((FPlatformTime::Seconds() - StartSeconds) * FPS));
    for (const FForgeShot &Shot : Shots)
    {
        if (Frame >= Shot.Frames)
        {
            Frame -= Shot.Frames;
            continue;
        }
        for (const FForgeLayer &Layer : Shot.Layers)
        {
            if (!Layer.Texture || Layer.Keys.IsEmpty())
                continue;
            FForgeKey K = Layer.Keys[0];
            for (int32 I = 1; I < Layer.Keys.Num(); ++I)
            {
                const FForgeKey &B = Layer.Keys[I];
                if (Frame <= B.Frame)
                {
                    const float T =
                        B.Frame == K.Frame
                            ? 0.f
                            : FMath::Clamp(float(Frame - K.Frame) / float(B.Frame - K.Frame), 0.f, 1.f);
                    K.X = FMath::Lerp(K.X, B.X, T);
                    K.Y = FMath::Lerp(K.Y, B.Y, T);
                    K.Scale = FMath::Lerp(K.Scale, B.Scale, T);
                    K.Opacity = FMath::Lerp(K.Opacity, B.Opacity, T);
                    break;
                }
                K = B;
            }
            const float IW = Layer.Texture->GetSizeX(), IH = Layer.Texture->GetSizeY();
            const float S = FMath::Max(Canvas->ClipX / IW, Canvas->ClipY / IH) * K.Scale;
            const FVector2D Size(IW * S, IH * S);
            FCanvasTileItem Tile(FVector2D(K.X * Canvas->ClipX, K.Y * Canvas->ClipY) - Size * .5f,
                                 Layer.Texture->GetResource(), Size, FLinearColor(1, 1, 1, K.Opacity));
            Tile.BlendMode = SE_BLEND_Translucent;
            Canvas->DrawItem(Tile);
        }
        break;
    }
    if (!RenderDirectory.IsEmpty() && !CaptureQueued)
    {
        if (int32(Canvas->ClipX) != Width || int32(Canvas->ClipY) != Height)
        {
            UE_LOG(LogTemp, Error, TEXT("Viewport %dx%d does not match animation %dx%d"),
                   int32(Canvas->ClipX), int32(Canvas->ClipY), Width, Height);
            FPlatformMisc::RequestExitWithStatus(true, 1);
            return;
        }
        PendingCapture = RenderDirectory / FString::Printf(TEXT("frame%08d.png"), FixedFrame);
        if (IFileManager::Get().FileExists(*PendingCapture))
        {
            UE_LOG(LogTemp, Error, TEXT("Refusing to overwrite: %s"), *PendingCapture);
            FPlatformMisc::RequestExitWithStatus(true, 1);
            return;
        }
        CaptureQueued = true;
        FScreenshotRequest::RequestScreenshot(PendingCapture, false, false);
    }
    else if (FixedFrame >= 0 && !CapturePath.IsEmpty() && !CaptureQueued && RenderDirectory.IsEmpty())
    {
        CaptureQueued = true;
        FScreenshotRequest::RequestScreenshot(CapturePath, false, false);
    }
}

void AForgeAnimationHUD::ScreenshotProcessed()
{
    if (!CaptureQueued || RenderDirectory.IsEmpty())
        return;
    if (!IFileManager::Get().FileExists(*PendingCapture))
    {
        UE_LOG(LogTemp, Error, TEXT("Screenshot was not written: %s"), *PendingCapture);
        FPlatformMisc::RequestExitWithStatus(true, 1);
        return;
    }
    ++FixedFrame;
    if (FixedFrame >= TotalFrames)
    {
        UE_LOG(LogTemp, Display, TEXT("Rendered %d frames to %s"), TotalFrames, *RenderDirectory);
        FPlatformMisc::RequestExitWithStatus(false, 0);
    }
    else
    {
        CaptureQueued = false;
    }
}

void AForgeAnimationHUD::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
    if (ScreenshotHandle.IsValid())
        FScreenshotRequest::OnScreenshotRequestProcessed().Remove(ScreenshotHandle);
    Super::EndPlay(EndPlayReason);
}
