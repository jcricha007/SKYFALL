#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "OxcartGameMode.generated.h"

/** Launch with  ...?game=/Script/UEReferenceApp.OxcartGameMode  to spawn the Oxcart EDF plane instead of the stock aircraft. */
UCLASS()
class UEREFERENCEAPP_API AOxcartGameMode : public AGameModeBase
{
	GENERATED_BODY()

public:
	AOxcartGameMode();
	virtual void BeginPlay() override;

	/** Removes the stock reference-app aircraft, compass and instruments from the level (matched by name; all actors are logged). */
	void CleanLevel();
	FTimerHandle CleanTimer;

	UPROPERTY(EditAnywhere, Category = "Oxcart")
	FVector SpawnLocationCm = FVector(0.0, 0.0, 15000.0);
};
