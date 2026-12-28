#pragma once

#include "CoreMinimal.h"
#include "GameFramework/HUD.h"
#include "OxcartHUD.generated.h"

UCLASS()
class UEREFERENCEAPP_API AOxcartHUD : public AHUD
{
	GENERATED_BODY()
public:
	virtual void DrawHUD() override;
private:
	void Text(const FString& S, float X, float Y, FLinearColor C, float Scale = 1.f);
	void Bar(float X, float Y, float W, float H, float Frac, FLinearColor C);
};
