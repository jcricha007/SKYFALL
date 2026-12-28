#pragma once
#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "RedpointWorld.generated.h"

class UExponentialHeightFogComponent;
class UInstancedStaticMeshComponent;
class FJsonObject;

struct FCesium3DTilesetLoadFailureDetails;

UCLASS()
class UEREFERENCEAPP_API URedpointWorld : public UActorComponent
{
    GENERATED_BODY()
public:
    URedpointWorld();
    bool Initialize();
    bool Enabled = false;
    FString Display = TEXT("Local scenery");
    FString Playback;
    FVector Position(const FVector& NorthEastUpCm) const;
    FQuat Rotation(const FQuat& NorthEastUpRotation, const FVector& WorldPosition) const;
protected:
    virtual void TickComponent(float Dt, ELevelTick Tick, FActorComponentTickFunction* Function) override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
private:
    bool InitializeWeatherEffects(const TSharedPtr<FJsonObject>& Weather);
    void TickWeatherEffects(float Dt);
    UPROPERTY() TObjectPtr<UExponentialHeightFogComponent> WeatherFog;
    UPROPERTY() TObjectPtr<UInstancedStaticMeshComponent> RainMeshes;
    UPROPERTY() TObjectPtr<UInstancedStaticMeshComponent> SnowMeshes;
    UPROPERTY() TObjectPtr<UInstancedStaticMeshComponent> CloudMeshes;
    double WeatherAnimationSeconds = 0;
    bool WindAnimation = false;
    FVector WeatherWindCmS = FVector::ZeroVector;
    double WeatherGustCmS = 0;
    void LoadFailed(const FCesium3DTilesetLoadFailureDetails& Details);
    void WriteState(const FString& State, double Progress);
    UPROPERTY() TObjectPtr<AActor> Georeference;
    UPROPERTY() TObjectPtr<AActor> Tileset;
    TArray<FVector> MarkerLLH;
    TArray<FVector> PhysicsLines;
    FString PhysicsLabel;
    FString WeatherLabel;
    FString Session, StatePath, Site;
    double Latitude = 0, Longitude = 0, Height = 0, LastStatus = -1;
    int32 Sequence = 0;
    bool LoadError = false;
};
