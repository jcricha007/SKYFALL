#include "OxcartGameMode.h"
#include "OxcartPlane.h"
#include "OxcartHUD.h"
#include "Kismet/GameplayStatics.h"
#include "GameFramework/PlayerController.h"
#include "EngineUtils.h"
#include "GameFramework/HUD.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "TimerManager.h"
#include "Components/PrimitiveComponent.h"

AOxcartGameMode::AOxcartGameMode()
{
	DefaultPawnClass = nullptr;   // the plane is not a pawn; we only view through its camera
	HUDClass = AOxcartHUD::StaticClass();
}

void AOxcartGameMode::CleanLevel()
{
	static const TCHAR* Kill[] = { TEXT("airliner"), TEXT("aircraft"), TEXT("jsbsim"), TEXT("compass"), TEXT("airplane"), TEXT("cockpit"), TEXT("instrument"), TEXT("cessna"), TEXT("panel") };
	TArray<AActor*> Doomed;
	for (TActorIterator<AActor> It(GetWorld()); It; ++It)
	{
		AActor* A = *It;
		if (!A || A->IsA<AOxcartPlane>() || A == this || A->IsA<AHUD>()) continue;
		const FString Name = A->GetName() + TEXT(" | ") + A->GetClass()->GetName();
		UE_LOG(LogTemp, Display, TEXT("Oxcart: level actor %s"), *Name);
		if (Name.Contains(TEXT("SunSky")) || Name.Contains(TEXT("StaticMeshActor")))
		{
			TInlineComponentArray<UActorComponent*> Comps; A->GetComponents(Comps);
			for (UActorComponent* C : Comps)
			{
				FString Mesh; if (const UStaticMeshComponent* SM = Cast<UStaticMeshComponent>(C)) Mesh = SM->GetStaticMesh() ? SM->GetStaticMesh()->GetName() : TEXT("none");
				UE_LOG(LogTemp, Display, TEXT("Oxcart:    component %s (%s) %s"), *C->GetName(), *C->GetClass()->GetName(), *Mesh);
				if (C->GetName().Contains(TEXT("compass"), ESearchCase::IgnoreCase) || Mesh.Contains(TEXT("compass"), ESearchCase::IgnoreCase) || Mesh.Contains(TEXT("runway"), ESearchCase::IgnoreCase) || Mesh.Contains(TEXT("terrain"), ESearchCase::IgnoreCase))
				{
					if (USceneComponent* SC = Cast<USceneComponent>(C)) { SC->SetVisibility(false, true); SC->SetHiddenInGame(true, true); }
					UE_LOG(LogTemp, Display, TEXT("Oxcart:    -> hidden"));
				}
			}
		}
		for (const TCHAR* K : Kill) if (Name.Contains(K, ESearchCase::IgnoreCase)) { Doomed.Add(A); break; }
	}
	for (AActor* A : Doomed) { UE_LOG(LogTemp, Display, TEXT("Oxcart: removing %s"), *A->GetName()); A->Destroy(); }
}

void AOxcartGameMode::BeginPlay()
{
	Super::BeginPlay();
	CleanLevel();
	GetWorldTimerManager().SetTimer(CleanTimer, this, &AOxcartGameMode::CleanLevel, 1.5f, false);   // catch anything the stock actors spawn late
	AOxcartPlane* Plane = GetWorld()->SpawnActor<AOxcartPlane>(AOxcartPlane::StaticClass(), SpawnLocationCm, FRotator::ZeroRotator);
	if (APlayerController* PC = UGameplayStatics::GetPlayerController(this, 0))
	{
		PC->SetViewTarget(Plane);
	}
}
