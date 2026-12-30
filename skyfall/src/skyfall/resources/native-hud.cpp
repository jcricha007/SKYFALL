// SKYFALL flight context over the existing OXCART reference scene.
#include "OxcartHUD.h"
#include "OxcartPlane.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "EngineUtils.h"
#include "HAL/PlatformTime.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"

void AOxcartHUD::Text(const FString& S, float X, float Y, FLinearColor C, float Scale)
{
    Canvas->SetDrawColor(C.ToFColor(true));
    Canvas->DrawText(GEngine->GetMediumFont(), S, X, Y, Scale, Scale);
}

void AOxcartHUD::Bar(float X, float Y, float W, float H, float Frac, FLinearColor C)
{
    DrawRect(FLinearColor(0, 0, 0, 0.6f), X, Y, W, H);
    DrawRect(C, X + 2, Y + 2, (W - 4) * FMath::Clamp(Frac, 0.f, 1.f), H - 4);
}

void AOxcartHUD::DrawHUD()
{
    Super::DrawHUD();
    if (!Canvas) return;
    AOxcartPlane* Plane = nullptr;
    for (TActorIterator<AOxcartPlane> It(GetWorld()); It; ++It) { Plane = *It; break; }
    if (!Plane || !Plane->bRedpointHudVisible) return;
    const float W = Canvas->SizeX, H = Canvas->SizeY;
    const float S = FMath::Clamp(FMath::Min(W / 1280.f, H / 720.f), 0.5f, 1.4f);
    const FLinearColor White(0.93f, 0.95f, 0.97f), Muted(0.64f, 0.71f, 0.76f);
    const FLinearColor SignalInk(0.58f, 0.71f, 0.89f), NoticeInk(0.85f, 0.89f, 0.94f);
    const FLinearColor AccentBar(0.08f, 0.17f, 0.32f), DarkInk(0.004f, 0.008f, 0.018f);
    const FLinearColor Panel(0.006f, 0.014f, 0.034f, 0.92f);
    const auto Label = [&](const FString& Value, float X, float Y, FLinearColor Color, float Size = 1.f)
    { Text(Value, X, Y, Color, Size * S); };
    const double ContextAge = FMath::Max(0.0, FPlatformTime::Seconds() - Plane->StatusReceivedAt);
    const bool ContextFresh = Plane->StatusSequence >= 0 && ContextAge < 1.5;
    const bool HeartbeatFresh = ContextFresh && Plane->StatusHeartbeatAge >= 0.0 &&
                                Plane->StatusHeartbeatAge + ContextAge < 3.0;

    // Top-left: actual dynamics samples. Pose availability and autopilot
    // heartbeat are independent; replay must never be called a live autopilot.
    DrawRect(Panel, 12*S, 12*S, 430*S, 176*S);
    DrawRect(AccentBar, 12*S, 12*S, 4*S, 176*S);
    Label(TEXT("SKYFALL  /  FLIGHT VIEW"), 26*S, 22*S, White, 1.2f);
    Label(FParse::Param(FCommandLine::Get(), TEXT("RedpointVulcanVisual"))
        ? TEXT("VULCAN VISUAL ONLY - dynamics unchanged")
        : TEXT("ESTIMATED / UNVALIDATED - visual terrain"), 26*S, 49*S, NoticeInk, 0.85f);
    Label(Plane->bLive ? TEXT("POSE STREAM: RECEIVING (LIVE OR REPLAY)") : Plane->bEverLive
        ? TEXT("POSE STREAM: STALE - HOLDING LAST POSE") : TEXT("POSE STREAM: WAITING"),
        26*S, 73*S, Plane->bLive ? SignalInk : NoticeInk, 0.85f);
    if (Plane->bEverLive)
    {
        static const TCHAR* Phases[] = { TEXT("HOLD"), TEXT("RAMP"), TEXT("FLIGHT"), TEXT("CRASHED") };
        const FLinearColor Ink = Plane->bLive ? White : Muted;
        Label(FString::Printf(TEXT("SIM %6.1f s   %s"), Plane->Pkt[0],
            Phases[FMath::Clamp(Plane->PktPhase, 0, 3)]), 26*S, 98*S, Ink);
        Label(FString::Printf(TEXT("AIRSPEED %5.1f m/s   HEIGHT/HOME %6.1f m"),
            Plane->Pkt[7], -Plane->Pkt[3]), 26*S, 124*S, Ink);
        Label(FString::Printf(TEXT("ROLL %+.1f   PITCH %+.1f   HDG %05.1f"),
            FMath::RadiansToDegrees(Plane->Pkt[4]), FMath::RadiansToDegrees(Plane->Pkt[5]),
            FMath::Fmod(FMath::RadiansToDegrees(Plane->Pkt[6]) + 360.f, 360.f)), 26*S, 151*S, Ink, 0.9f);
    }

    // In the persistent viewer the lower pane owns vehicle-specific MAVLink.
    if (FParse::Param(FCommandLine::Get(), TEXT("SkyfallWorkspace"))) return;

    // Top-right: source-filtered ArduPlane observations, never inferred from
    // the trajectory, caption words, or a viewer key.
    const float Right = W - 350*S;
    DrawRect(Panel, Right, 12*S, 338*S, 176*S);
    Label(TEXT("ARDUPLANE / OBSERVED STATE"), Right+14*S, 24*S, Muted, 0.9f);
    if (HeartbeatFresh)
    {
        Label(FString::Printf(TEXT("%s   |   %s"), *Plane->StatusMode,
            Plane->StatusArmed ? TEXT("ARMED") : TEXT("DISARMED")),
            Right+14*S, 52*S, Plane->StatusArmed ? SignalInk : White, 1.2f);
        Label(FString::Printf(TEXT("HEARTBEAT AGE %.1f s"), Plane->StatusHeartbeatAge + ContextAge),
            Right+14*S, 82*S, Muted, 0.85f);
        const FString Item = Plane->StatusMissionSeq < 0 ? TEXT("--") : FString::FromInt(Plane->StatusMissionSeq);
        const FString Count = Plane->StatusMissionCount < 0 ? TEXT("--") : FString::FromInt(Plane->StatusMissionCount);
        Label(FString::Printf(TEXT("MISSION ITEM %s   COUNT %s"), *Item, *Count), Right+14*S, 107*S, White, 0.9f);
    }
    else
    {
        Label(Plane->StatusSequence < 0 ? TEXT("AUTOPILOT CONTEXT: UNAVAILABLE") : TEXT("AUTOPILOT CONTEXT: STALE"),
            Right+14*S, 53*S, NoticeInk, 0.85f);
        Label(TEXT("Mode / arm / mission: unknown"), Right+14*S, 82*S, Muted, 0.85f);
    }
    Label(ContextFresh && Plane->StatusGcsReady ? TEXT("UPLOAD VERIFIED - MP MAY CONNECT") : TEXT("MP: WAIT FOR UPLOAD VERIFICATION"),
        Right+14*S, 135*S, ContextFresh && Plane->StatusGcsReady ? SignalInk : NoticeInk, 0.8f);
    Label(TEXT("TCP 127.0.0.1:5762  |  connection not monitored"), Right+14*S, 160*S, Muted, 0.72f);

    // Caption is the observed STATUSTEXT chunk with original severity/receipt age.
    // It fades out by age; silence does not mean a failsafe cleared.
    const double MessageAge = Plane->StatusTextAge + ContextAge;
    if (ContextFresh && Plane->StatusTextAge >= 0.0 && MessageAge < 8.0 && !Plane->StatusText.IsEmpty())
    {
        const bool bUrgent = Plane->StatusSeverity <= 3;
        const FString Prefix = bUrgent ? TEXT("ARDUPLANE / ALERT: ") :
            Plane->StatusSeverity == 4 ? TEXT("ARDUPLANE / WARNING: ") : TEXT("ARDUPLANE: ");
        const FString Message = Prefix + Plane->StatusText;
        float TW = 0, TH = 0;
        GetTextSize(Message, TW, TH, GEngine->GetMediumFont(), 1.2f*S);
        const float Scale = FMath::Min(1.2f*S, 1.2f*S*(W-48*S)/FMath::Max(TW, 1.f));
        GetTextSize(Message, TW, TH, GEngine->GetMediumFont(), Scale);
        const float Y = 205*S;
        DrawRect(bUrgent ? White : Panel, (W-TW)*0.5f-12*S, Y-5*S, TW+24*S, TH+12*S);
        Text(Message, (W-TW)*0.5f, Y, bUrgent ? DarkInk :
             Plane->StatusSeverity <= 4 ? NoticeInk : White, Scale);
    }

    // Bottom-left: actual received actuator outputs. Viewer controls never
    // substitute for the servo/throttle values in the dynamics packet.
    const float Bottom = H - 150*S;
    DrawRect(Panel, 12*S, Bottom, 360*S, 138*S);
    Label(TEXT("ACTUATORS / RECEIVED OUTPUT"), 26*S, Bottom+10*S, Muted, 0.85f);
    if (Plane->bEverLive)
    {
        const FLinearColor Ink = Plane->bLive ? SignalInk : Muted;
        Label(FString::Printf(TEXT("THROTTLE %3.0f%%"), Plane->Pkt[11]*100.f), 26*S, Bottom+35*S, White, 0.9f);
        Bar(26*S, Bottom+59*S, 326*S, 12*S, Plane->Pkt[11], Ink);
        Label(FString::Printf(TEXT("AIL %+.2f  ELE %+.2f  RUD %+.2f"),
            Plane->Pkt[8], Plane->Pkt[9], Plane->Pkt[10]), 26*S, Bottom+83*S, Ink, 0.85f);
        Label(TEXT("Normalized surfaces [-1, 1]"), 26*S, Bottom+108*S, Muted, 0.8f);
    }

    DrawRect(Panel, W-350*S, H-117*S, 338*S, 105*S);
    static const TCHAR* Cameras[] = { TEXT("CHASE"), TEXT("CLOSE"), TEXT("COCKPIT"), TEXT("FAR") };
    Label(FString::Printf(TEXT("CAMERA  %s"), Cameras[FMath::Clamp(Plane->CamMode, 0, 3)]),
          W-336*S, H-107*S, White, 0.95f);
    Label(TEXT("1 chase   2 close   3 cockpit   4 far"), W-336*S, H-79*S, Muted, 0.85f);
    Label(TEXT("C cycle   H show/hide HUD"), W-336*S, H-55*S, Muted, 0.85f);
    Label(TEXT("Camera keys only - no aircraft commands"), W-336*S, H-31*S, NoticeInk, 0.75f);
}
