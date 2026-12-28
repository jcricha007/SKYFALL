#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "SkyfallDummy.generated.h"
class FSocket;
class UCameraComponent;

UCLASS()
class ASkyfallDummyPawn : public APawn {
    GENERATED_BODY()
public:
    ASkyfallDummyPawn();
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
class ASkyfallDummyHUD : public AHUD {
    GENERATED_BODY()
    virtual void DrawHUD() override;
};
UCLASS()
class ASkyfallDummyMode : public AGameModeBase {
    GENERATED_BODY()
public:
    ASkyfallDummyMode();
    virtual void StartPlay() override;
private:
    void BuildTerrain();
};
