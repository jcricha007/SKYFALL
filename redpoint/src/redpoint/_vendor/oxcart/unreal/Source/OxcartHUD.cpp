#include "OxcartHUD.h"
#include "OxcartPlane.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "EngineUtils.h"

void AOxcartHUD::Text(const FString& S, float X, float Y, FLinearColor C, float Scale)
{
	Canvas->SetDrawColor(C.ToFColor(true));
	Canvas->DrawText(GEngine->GetMediumFont(), S, X, Y, Scale, Scale);
}

void AOxcartHUD::Bar(float X, float Y, float W, float H, float Frac, FLinearColor C)
{
	DrawRect(FLinearColor(0, 0, 0, 0.55f), X, Y, W, H);
	DrawRect(C, X + 2, Y + 2, (W - 4) * FMath::Clamp(Frac, 0.f, 1.f), H - 4);
}

void AOxcartHUD::DrawHUD()
{
	Super::DrawHUD();
	AOxcartPlane* Pl = nullptr;
	for (TActorIterator<AOxcartPlane> It(GetWorld()); It; ++It) { Pl = *It; break; }
	if (!Pl || !Canvas) return;

	const float W = Canvas->SizeX, H = Canvas->SizeY;
	static const TCHAR* Ph[] = { TEXT("ON RAMP - press SPACE to launch"), TEXT("LAUNCHING"), TEXT("FLIGHT"), TEXT("CRASHED - press R to reset") };
	const FLinearColor Green(0.4f, 1.f, 0.5f), White(1, 1, 1), Yellow(1.f, 0.9f, 0.3f), Red(1.f, 0.35f, 0.3f);

	// top-left: status
	DrawRect(FLinearColor(0, 0, 0, 0.45f), 12, 12, 420, 118);
	if (Pl->bLive)
	{
		const int32 P = FMath::Clamp(Pl->PktPhase, 0, 3);
		Text(Ph[P], 24, 20, P == 3 ? Red : Green, 1.1f);
		const float Kmh = Pl->Pkt[7] * 3.6f;
		Text(FString::Printf(TEXT("AIRSPEED  %5.1f m/s  (%3.0f km/h)"), Pl->Pkt[7], Kmh), 24, 48, White);
		Text(FString::Printf(TEXT("ALTITUDE  %5.1f m"), -Pl->Pkt[3]), 24, 68, White);
		Text(FString::Printf(TEXT("PITCH %4.0f   ROLL %4.0f   HDG %3.0f"), FMath::RadiansToDegrees(Pl->Pkt[5]), FMath::RadiansToDegrees(Pl->Pkt[4]), FMath::Fmod(FMath::RadiansToDegrees(Pl->Pkt[6]) + 360.f, 360.f)), 24, 88, White);
		Text(Pl->bAssist ? TEXT("MODE: ASSIST (stabilized)   [F] raw") : TEXT("MODE: RAW surfaces   [F] assist"), 24, 108, Pl->bAssist ? Green : Yellow);
	}
	else
	{
		Text(TEXT("DEMO (scripted, not physics)"), 24, 20, Yellow, 1.1f);
		Text(TEXT("Start the sim:  python sim/manual.py"), 24, 48, White);
	}

	// captions from the demo director (top centre); headings are large and fade after a while
	{
		const double Age = GetWorld()->GetTimeSeconds() - Pl->CaptionTime;
		const int32 NC = Pl->Captions.Num();
		if (NC && Age < 9.0)
		{
			const float Fade = Age < 6.0 ? 1.f : float(1.0 - (Age - 6.0) / 3.0);
			for (int32 k = 0; k < NC && k < 4; ++k)      // k = 0 is the newest line
			{
				const FString& S = Pl->Captions[NC - 1 - k];
				const bool bNew = k == 0;
				const float Scale = bNew ? (Pl->bCaptionBig ? 2.4f : 1.9f) : 1.1f;
				const FLinearColor Col = bNew ? (Pl->bCaptionBig ? FLinearColor(1.f, 0.85f, 0.25f) : FLinearColor(1.f, 1.f, 1.f)) : FLinearColor(0.75f, 0.8f, 0.9f);
				float TW = 0, TH = 0; GetTextSize(S, TW, TH, GEngine->GetMediumFont(), Scale);
				const float Y = bNew ? 16.f : 62.f + (k - 1) * 22.f;
				DrawRect(FLinearColor(0, 0, 0, 0.45f * Fade * (bNew ? 1.f : 0.7f)), (W - TW) * 0.5f - 12, Y - 4, TW + 24, TH + 8);
				Canvas->SetDrawColor(FLinearColor(Col.R, Col.G, Col.B, Fade).ToFColor(true));
				Canvas->DrawText(GEngine->GetMediumFont(), S, (W - TW) * 0.5f, Y, Scale, Scale);
			}
		}
	}

	// bottom-left: throttle + stick
	const float bx = 24, by = H - 140;
	DrawRect(FLinearColor(0, 0, 0, 0.45f), 12, by - 12, 300, 128);
	Text(FString::Printf(TEXT("THROTTLE %3.0f%%"), Pl->CmdThr * 100.f), bx, by, White);
	Bar(bx, by + 20, 260, 16, Pl->CmdThr, FLinearColor(1.f, 0.6f, 0.15f));
	Text(FString::Printf(TEXT("INPUT    AIL %+.2f  ELE %+.2f  RUD %+.2f"), Pl->CmdAil, Pl->CmdEle + Pl->Trim, Pl->CmdRud), bx, by + 40, White);
	Text(FString::Printf(TEXT("SURFACE  AIL %+.2f  ELE %+.2f  RUD %+.2f"), Pl->Pkt[8], Pl->Pkt[9], Pl->Pkt[10]), bx, by + 58, Pl->bAssist ? Yellow : White);
	// stick box
	const float sx = bx + 200, sy = by + 62, S = 50;
	DrawRect(FLinearColor(0, 0, 0, 0.6f), sx, sy, S, S);
	DrawRect(FLinearColor(1, 1, 1, 0.9f), sx + S / 2 + Pl->CmdAil * S / 2 - 3, sy + S / 2 + (Pl->CmdEle + Pl->Trim) * -S / 2 - 3, 6, 6);
	Text(FString::Printf(TEXT("TRIM %+.2f"), Pl->Trim), bx, by + 78, White);
	Text(FString::Printf(TEXT("CAM: %s  [C]"), Pl->CamMode == 0 ? TEXT("chase") : Pl->CamMode == 1 ? TEXT("close") : Pl->CamMode == 2 ? TEXT("cockpit") : TEXT("far")), bx, by + 96, White);

	// bottom-right: help
	const TCHAR* Help[] = { TEXT("W / S        throttle up / down"), TEXT("Shift / Ctrl   full / idle"), TEXT("Arrows L/R   aileron (roll)"),
		TEXT("Arrows U/D   elevator (U = nose down)"), TEXT("A / D        rudder"), TEXT("PgUp/PgDn trim   X  recenter"),
		TEXT("SPACE        launch    R  reset"), TEXT("F assist  C camera  I invert pitch"),
		TEXT("DEMO: 1-8 maneuver  N skip  L land  H again") };
	DrawRect(FLinearColor(0, 0, 0, 0.45f), W - 372, H - 12 - 9 * 20 - 8, 360, 9 * 20 + 16);
	for (int32 i = 0; i < 9; ++i) Text(Help[i], W - 360, H - 12 - 9 * 20 + i * 20, FLinearColor(0.85f, 0.9f, 1.f), 0.95f);
}
