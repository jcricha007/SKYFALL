// Oxcart EDF demo: renders the plane from the assembly STL, moves it from the live simulation
// (sim/bridge.py or sim/manual.py stream pose over UDP) and sends keyboard controls to sim/manual.py.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "InputCoreTypes.h"
#include "OxcartPlane.generated.h"

class UProceduralMeshComponent;
class UCameraComponent;
class UStaticMeshComponent;
class FSocket;
class FInternetAddr;
class UMaterialInstanceDynamic;

UCLASS()
class UEREFERENCEAPP_API AOxcartPlane : public AActor
{
	GENERATED_BODY()

public:
	AOxcartPlane();

	/** Resolved at start: -OxcartStl=<file>, else $OXCART_STL, else assets/edf_demo_assembly.stl found by searching up from the project folder. */
	UPROPERTY(EditAnywhere, Category = "Oxcart")
	FString StlPath;
	/** Mesh pivot = aircraft CG in STL millimetres (x aft, z up). */
	UPROPERTY(EditAnywhere, Category = "Oxcart")
	FVector CgStlMm = FVector(393.9, 0.0, 8.0);
	UPROPERTY(EditAnywhere, Category = "Oxcart")
	FLinearColor PlaneColor = FLinearColor(0.82f, 0.84f, 0.88f);

	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") int32 ListenPort = 9003;     // pose from the sim
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") int32 ControlPort = 9004;    // keyboard -> sim/manual.py
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") float RampAngleDeg = 30.f;
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") float RampLengthCm = 360.f;
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") float RampBaseHeightCm = 30.f;
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") float BellyBelowCgCm = 7.2f;
	UPROPERTY(EditAnywhere, Category = "Oxcart|Live") float PlaybackDelayS = 0.05f;

	UPROPERTY(EditAnywhere, Category = "Oxcart|Demo") float CircleSpeedCmS = 2000.f;
	UPROPERTY(EditAnywhere, Category = "Oxcart|Demo") bool bAcrobatics = true;

	// ---- read by the HUD
	float ScaleF = 1.f;                       // -OxcartScale=3.05 on the command line (matches scale: linear in the scenario yaml)
	// show captions from sim/demo.py (UDP 9006): lines starting with "#" are headings
	TArray<FString> Captions; double CaptionTime = -100.0; bool bCaptionBig = false;
	int32 CmdKey = 0; float CmdKeyHold = 0.f;   // demo key command (1..8 maneuvers, 20 skip, 21 land, 22 restart)
	bool bLive = false;
	bool bEverLive = false;
	int32 PktPhase = 0;
	float Pkt[12] = {};                       // t, N, E, D, roll, pitch, yaw, airspeed, ail, ele, rud, thr
	float CmdAil = 0, CmdEle = 0, CmdRud = 0, CmdThr = 0, Trim = 0;
	bool bAssist = true;
	bool bInvertPitch = false;
	int32 CamMode = 0;                        // 0 chase, 1 close, 2 cockpit, 3 far

protected:
	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;
	virtual void Tick(float DeltaSeconds) override;

private:
	bool BuildMeshFromStl();
	bool ReceiveLatest();
	void TickDemo(float DeltaSeconds);
	void TickInput(float DeltaSeconds);
	void SendControls();
	void ApplyCamera(float Dt);
	void BuildTerrain();
	void ReceiveCaptions();

	UPROPERTY() TObjectPtr<USceneComponent> Pivot;
	UPROPERTY() TObjectPtr<UProceduralMeshComponent> Body;
	UPROPERTY() TObjectPtr<UCameraComponent> Cam;
	UPROPERTY() TObjectPtr<UStaticMeshComponent> Ramp;
	UPROPERTY() TObjectPtr<UMaterialInstanceDynamic> BodyMat;
	UPROPERTY() TObjectPtr<UProceduralMeshComponent> Ground;   // static landscape (hills, lake, fields)

	FSocket* Sock = nullptr;
	FSocket* CtlSock = nullptr;
	FSocket* CapSock = nullptr;
	TSharedPtr<FInternetAddr> CtlAddr;
	FVector HomeCm = FVector::ZeroVector;
	double LastPacketTime = -100.0;
	struct FSample { double T; FVector P; FQuat Q; };
	TArray<FSample> Buffer;
	double ClockOffset = 1e9;

	FQuat Rot = FQuat::Identity;
	FVector CamPos = FVector::ZeroVector;
	FVector FwdSmooth = FVector::ForwardVector;
	float ManeuverTime = 0.f;
	bool bLaunchEdge = false, bResetEdge = false;
	TMap<FKey, bool> PrevKeys;
};
