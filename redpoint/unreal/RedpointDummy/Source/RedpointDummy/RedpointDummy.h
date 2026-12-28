#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "RedpointDummy.generated.h"
class FSocket;
class UCameraComponent;

UCLASS()
class ARedpointDummyPawn : public APawn {
    GENERATED_BODY()
public:
    ARedpointDummyPawn();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
    FString Link = TEXT("WAITING FOR UDP 9003");
    float SimTime=0, Altitude=0, Airspeed=0;
    uint64 Packets=0, Rejected=0;
    int32 CameraMode=0;
private:
    FSocket* Socket=nullptr;
    double LastArrival=0;
    UPROPERTY() UCameraComponent* Camera;
};
UCLASS()
class ARedpointDummyHUD : public AHUD {
    GENERATED_BODY()
    virtual void DrawHUD() override;
};
UCLASS()
class ARedpointDummyMode : public AGameModeBase {
    GENERATED_BODY()
public:
    ARedpointDummyMode();
    virtual void StartPlay() override;
private:
    void BuildTerrain();
};
