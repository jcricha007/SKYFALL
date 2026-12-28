// Scenery adapted from the pinned OXCART overlay (see docs/UNREAL.md).
// Visual only: no terrain or obstacle collision is fed to ArduPlane.
#include "RedpointDummy.h"
#include "ProceduralMeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SceneComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "Materials/MaterialInstanceDynamic.h"

namespace
{
	uint32 Hash2(int32 a, int32 b) { uint32 h = uint32(a) * 374761393u + uint32(b) * 668265263u; h = (h ^ (h >> 13)) * 1274126177u; return h ^ (h >> 16); }
	float Rand01(int32 a, int32 b) { return (Hash2(a, b) & 0xFFFF) / 65535.f; }
	float Smooth(float t) { return t * t * (3.f - 2.f * t); }
	float SS(float e0, float e1, float x) { return Smooth(FMath::Clamp((x - e0) / (e1 - e0), 0.f, 1.f)); }
	float VNoise(float x, float y)
	{
		const int32 xi = FMath::FloorToInt(x), yi = FMath::FloorToInt(y);
		const float fx = Smooth(x - xi), fy = Smooth(y - yi);
		return FMath::Lerp(FMath::Lerp(Rand01(xi, yi), Rand01(xi + 1, yi), fx), FMath::Lerp(Rand01(xi, yi + 1), Rand01(xi + 1, yi + 1), fx), fy);
	}
	float Fbm(float x, float y) { float s = 0, a = 0.5f, f = 1.f; for (int i = 0; i < 4; ++i) { s += a * VNoise(x * f, y * f); f *= 2.f; a *= 0.5f; } return s; }

	// Terrain height in metres at (x = north, y = east) from home. Flat around the field, rolling hills beyond ~1 km,
	// a lake to the north-east, and a ring of mountains at 2.2-3.5 km that falls back to zero at the map edge.
	float TerrainH(float x, float y)
	{
		const float r = FMath::Sqrt(x * x + y * y);
		const float hills = (Fbm(x / 700.f + 11.f, y / 700.f + 5.f) - 0.35f) * 140.f;
		const float mount = SS(2200.f, 3300.f, r) * (Fbm(x / 1400.f + 3.f, y / 1400.f + 9.f) * 420.f + 80.f) * (1.f - SS(3500.f, 4000.f, r));
		float h = SS(950.f, 1700.f, r) * FMath::Max(hills, -6.f) + mount;
		const float dl = FMath::Sqrt(FMath::Square(x + 1700.f) + FMath::Square(y - 1100.f));       // lake basin
		return FMath::Lerp(-4.f, h, SS(380.f, 620.f, dl));
	}

	bool IsForest(float x, float y, float h, float r) { return r > 450.f && h > 1.5f && h < 190.f && Fbm(x / 300.f + 40.f, y / 300.f + 70.f) > 0.58f; }
	bool OnAirstrip(float x, float y) { return FMath::Abs(y) < 15.f && x > -450.f && x < 700.f; }
	bool OnRoad(float x, float y) { return FMath::Abs(x - 500.f) < 10.f || FMath::Abs(y + 400.f) < 10.f; }

	FLinearColor TerrainColor(float x, float y, float h, float slope)
	{
		const float r = FMath::Sqrt(x * x + y * y);
		const float n = Fbm(x / 60.f, y / 60.f);
		if (h < -0.6f) return FLinearColor(0.04f, 0.20f + 0.05f * n, 0.42f + 0.1f * n);                         // lake
		if (h < 1.0f && FMath::Sqrt(FMath::Square(x + 1700.f) + FMath::Square(y - 1100.f)) < 700.f) return FLinearColor(0.68f, 0.62f, 0.42f);   // beach
		if (h > 300.f) return FLinearColor(0.92f, 0.94f, 0.97f);                                                // snow caps
		if (h > 190.f || slope > 0.62f) return FLinearColor(0.42f + 0.1f * n, 0.38f + 0.08f * n, 0.34f);       // rock
		if (OnAirstrip(x, y)) return FLinearColor(0.50f, 0.70f, 0.28f) * (((FMath::FloorToInt(y / 15.f)) & 1) ? 1.05f : 0.95f);
		if (r < 1900.f && OnRoad(x, y) && h < 8.f) return FLinearColor(0.23f, 0.23f, 0.24f);
		if (IsForest(x, y, h, r)) return FLinearColor(0.06f, 0.18f + 0.06f * n, 0.06f);
		if (r < 1800.f && slope < 0.25f)                                                                        // patchwork farmland
		{
			const int32 fx = FMath::FloorToInt(x / 130.f), fy = FMath::FloorToInt(y / 95.f); const uint32 id = Hash2(fx, fy);
			static const FLinearColor Pal[] = { FLinearColor(0.30f, 0.52f, 0.14f), FLinearColor(0.60f, 0.54f, 0.20f), FLinearColor(0.36f, 0.25f, 0.14f), FLinearColor(0.20f, 0.42f, 0.12f), FLinearColor(0.42f, 0.58f, 0.22f), FLinearColor(0.66f, 0.60f, 0.28f) };
			FLinearColor C = Pal[id % 6];
			if (id % 3 == 0) C = C * (((FMath::FloorToInt(y / 6.f)) & 1) ? 1.10f : 0.92f);                      // crop rows
			return C * (0.92f + 0.16f * n);
		}
		return FLinearColor(0.20f, 0.38f, 0.12f) * (0.8f + 0.4f * n);                                           // hill grass
	}
}

void ARedpointDummyMode::BuildTerrain()
{
	// GameMode is a hidden AInfo actor. Components owned by it are hidden too,
	// even when their own visibility flag is true. Give scenery a visible owner.
	AActor* Scenery = GetWorld()->SpawnActor<AActor>(FVector::ZeroVector, FRotator::ZeroRotator);
	if (!Scenery)
	{
		UE_LOG(LogTemp, Error, TEXT("REDPOINT: could not create scenery actor"));
		return;
	}
	Scenery->Tags.Add(FName(TEXT("REDPOINT_SCENERY")));
	Scenery->SetActorHiddenInGame(false);
	Scenery->SetActorEnableCollision(false);
	USceneComponent* SceneRoot = NewObject<USceneComponent>(Scenery, TEXT("SceneryRoot"));
	Scenery->SetRootComponent(SceneRoot);
	Scenery->AddInstanceComponent(SceneRoot);
	SceneRoot->RegisterComponent();

	const int32 N = 200;           // cells each side
	const float Cell = 20.f;       // metres  -> map is +-4 km
	const int32 W = 2 * N + 1;
	TArray<float> Hg; Hg.SetNumUninitialized(W * W);
	for (int32 i = 0; i < W; ++i) for (int32 j = 0; j < W; ++j) Hg[i * W + j] = TerrainH((i - N) * Cell, (j - N) * Cell);
	auto H = [&](int32 i, int32 j) { return Hg[FMath::Clamp(i, 0, W - 1) * W + FMath::Clamp(j, 0, W - 1)]; };
	const FVector L = FVector(0.45f, -0.35f, 0.82f).GetSafeNormal();
	auto Nrm = [&](int32 i, int32 j) { return FVector(-(H(i + 1, j) - H(i - 1, j)) / (2.f * Cell), -(H(i, j + 1) - H(i, j - 1)) / (2.f * Cell), 1.f).GetSafeNormal(); };

	TArray<FVector> V; TArray<int32> T; TArray<FVector> Nr; TArray<FColor> C;
	const int32 Q = 2 * N; V.Reserve(4 * Q * Q); T.Reserve(6 * Q * Q); Nr.Reserve(4 * Q * Q); C.Reserve(4 * Q * Q);
	for (int32 i = 0; i < Q; ++i)
	for (int32 j = 0; j < Q; ++j)
	{
		const float cx = (i - N + 0.5f) * Cell, cy = (j - N + 0.5f) * Cell;
		const float hc = 0.25f * (H(i, j) + H(i + 1, j) + H(i, j + 1) + H(i + 1, j + 1));
		const float slope = FMath::Sqrt(FMath::Square(H(i + 1, j) - H(i, j)) + FMath::Square(H(i, j + 1) - H(i, j))) / Cell;
		const FLinearColor Base = TerrainColor(cx, cy, hc, slope);
		const int32 ii[4] = { i, i + 1, i + 1, i }, jj[4] = { j, j, j + 1, j + 1 };
		const int32 b = V.Num();
		for (int k = 0; k < 4; ++k)
		{
			const FVector n = Nrm(ii[k], jj[k]);
			const float shade = 0.60f + 0.40f * FMath::Max(0.f, FVector::DotProduct(n, L));
			V.Add(FVector((ii[k] - N) * Cell, (jj[k] - N) * Cell, H(ii[k], jj[k])) * 100.0);
			Nr.Add(n); C.Add((Base * shade).ToFColor(true));
		}
		T.Append({ b, b + 3, b + 2, b, b + 2, b + 1 });
	}
	auto* Ground = NewObject<UProceduralMeshComponent>(Scenery, TEXT("Terrain"));
	Scenery->AddInstanceComponent(Ground);
	Ground->SetupAttachment(SceneRoot);
	Ground->bUseAsyncCooking = false;
	Ground->RegisterComponent();
	Ground->SetUsingAbsoluteLocation(true); Ground->SetUsingAbsoluteRotation(true);
	Ground->CreateMeshSection(0, V, T, Nr, TArray<FVector2D>(), C, TArray<FProcMeshTangent>(), false);
	const float R = 2000000.f;                                                       // far field beyond the map
	Ground->CreateMeshSection(1, { FVector(-R, -R, -300), FVector(R, -R, -300), FVector(R, R, -300), FVector(-R, R, -300) }, { 0, 3, 2, 0, 2, 1 },
		{ FVector::UpVector, FVector::UpVector, FVector::UpVector, FVector::UpVector }, TArray<FVector2D>(),
		{ FColor(60, 90, 50), FColor(60, 90, 50), FColor(60, 90, 50), FColor(60, 90, 50) }, TArray<FProcMeshTangent>(), false);
	UMaterialInterface* VM = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/EngineDebugMaterials/VertexColorMaterial.VertexColorMaterial"));
	if (VM) { Ground->SetMaterial(0, VM); Ground->SetMaterial(1, VM); }
	else UE_LOG(LogTemp, Error, TEXT("REDPOINT: terrain vertex-color material is missing"));
	Ground->SetWorldLocation(FVector(0, 0, 0.f + 0.3f));
	Ground->SetCollisionEnabled(ECollisionEnabled::NoCollision); Ground->SetCastShadow(false);

	// ---- instanced trees and buildings
	UStaticMesh* Cone = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cone.Cone"));
	UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
	UMaterialInterface* BM = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
	auto MakeISM = [&](UStaticMesh* M, const FLinearColor& Col) -> UInstancedStaticMeshComponent*
	{
		UInstancedStaticMeshComponent* I = NewObject<UInstancedStaticMeshComponent>(Scenery);
		Scenery->AddInstanceComponent(I);
		I->SetupAttachment(SceneRoot);
		I->SetStaticMesh(M); I->SetMobility(EComponentMobility::Movable); I->RegisterComponent();
		I->SetUsingAbsoluteLocation(true); I->SetUsingAbsoluteRotation(true); I->SetUsingAbsoluteScale(true);
		I->SetWorldLocation(FVector::ZeroVector);
		I->SetCollisionEnabled(ECollisionEnabled::NoCollision); I->SetCastShadow(false);
		if (BM) { UMaterialInstanceDynamic* MI = UMaterialInstanceDynamic::Create(BM, Scenery); MI->SetVectorParameterValue(TEXT("Color"), Col); I->SetMaterial(0, MI); }
		return I;
	};
	if (!Cone || !Cube) return;
	UInstancedStaticMeshComponent* Trees = MakeISM(Cone, FLinearColor(0.05f, 0.20f, 0.06f));
	UInstancedStaticMeshComponent* Pines = MakeISM(Cone, FLinearColor(0.10f, 0.28f, 0.09f));
	UInstancedStaticMeshComponent* WallsW = MakeISM(Cube, FLinearColor(0.85f, 0.83f, 0.78f));
	UInstancedStaticMeshComponent* WallsT = MakeISM(Cube, FLinearColor(0.62f, 0.50f, 0.36f));
	UInstancedStaticMeshComponent* WallsG = MakeISM(Cube, FLinearColor(0.50f, 0.52f, 0.55f));
	UInstancedStaticMeshComponent* Roofs = MakeISM(Cube, FLinearColor(0.55f, 0.15f, 0.10f));
	const FVector Z0(0, 0, 0.f);
	TArray<FTransform> TreeT, PineT, WWt, WTt, WGt, RoofT;
	// forests: jittered grid, 25 m spacing
	for (float x = -3900.f; x < 3900.f; x += 25.f)
	for (float y = -3900.f; y < 3900.f; y += 25.f)
	{
		const int32 ix = FMath::RoundToInt(x / 25.f), iy = FMath::RoundToInt(y / 25.f);
		const float px = x + (Rand01(ix, iy) - 0.5f) * 20.f, py = y + (Rand01(iy, ix + 7) - 0.5f) * 20.f;
		const float h = TerrainH(px, py), r = FMath::Sqrt(px * px + py * py);
		const bool bForest = IsForest(px, py, h, r) && Rand01(ix + 3, iy + 5) < 0.85f;
		const bool bGrove = r < 1800.f && h > 0.5f && Rand01(ix / 3, iy / 3) > 0.985f && Rand01(ix, iy + 11) < 0.7f && !OnAirstrip(px, py) && !OnRoad(px, py);
		if (!bForest && !bGrove) continue;
		const float w = 6.f + 5.f * Rand01(ix + 1, iy + 2), hh = 11.f + 10.f * Rand01(ix + 9, iy + 4);
		const FTransform Tf(FRotator::ZeroRotator, FVector(px, py, h + hh * 0.5f) * 100.0 + Z0, FVector(w, w, hh));
		((Rand01(ix, iy) < 0.5f) ? TreeT : PineT).Add(Tf);
	}
	// farmhouses and barns in the farmland
	for (int32 cx = -5; cx <= 5; ++cx) for (int32 cy = -5; cy <= 5; ++cy)
	{
		if (Rand01(cx + 100, cy + 100) > 0.45f) continue;
		const float px = cx * 340.f + (Rand01(cx, cy) - 0.5f) * 200.f, py = cy * 340.f + (Rand01(cy, cx + 3) - 0.5f) * 200.f;
		const float r = FMath::Sqrt(px * px + py * py);
		if (r < 250.f || r > 1750.f || OnRoad(px, py) || (FMath::Abs(px) < 140.f && py > -200.f && py < 520.f)) continue;
		const float h = TerrainH(px, py); if (h < 0.5f || h > 8.f) continue;
		const float w = 10.f + 6.f * Rand01(cx, cy + 9), d = 8.f + 4.f * Rand01(cx + 5, cy), wh = 4.5f + 1.5f * Rand01(cx + 2, cy + 2);
		const FRotator Yaw(0.f, 90.f * FMath::FloorToInt(Rand01(cx, cy + 4) * 4.f), 0.f);
		((Rand01(cx, cy + 6) < 0.6f) ? WWt : WTt).Add(FTransform(Yaw, FVector(px, py, h + wh * 0.5f) * 100.0 + Z0, FVector(w, d, wh)));
		RoofT.Add(FTransform(Yaw, FVector(px, py, h + wh + 0.5f) * 100.0 + Z0, FVector(w + 1.f, d + 1.f, 1.f)));
	}
	// a small town south-west of the field
	for (int32 a = 0; a < 7; ++a) for (int32 b2 = 0; b2 < 7; ++b2)
	{
		if (Rand01(a + 200, b2 + 200) > 0.8f) continue;
		const float px = -1050.f + a * 48.f, py = -650.f + b2 * 48.f;
		const float h = TerrainH(px, py), bh = 7.f + 20.f * FMath::Pow(Rand01(a, b2 + 40), 2.f);
		WGt.Add(FTransform(FRotator::ZeroRotator, FVector(px, py, h + bh * 0.5f) * 100.0 + Z0, FVector(18.f + 8.f * Rand01(a + 1, b2), 18.f + 8.f * Rand01(a, b2 + 1), bh)));
	}
	Trees->AddInstances(TreeT, false, true); Pines->AddInstances(PineT, false, true);
	WallsW->AddInstances(WWt, false, true); WallsT->AddInstances(WTt, false, true); WallsG->AddInstances(WGt, false, true); Roofs->AddInstances(RoofT, false, true);
	UE_LOG(LogTemp, Display, TEXT("REDPOINT: terrain built: %d quads, %d trees, %d houses, %d town buildings"), Q * Q, TreeT.Num() + PineT.Num(), WWt.Num() + WTt.Num(), WGt.Num());
	UE_LOG(LogTemp, Display, TEXT("REDPOINT: scenery owner=%s hidden=%d terrain registered=%d visible=%d material=%s"),
		*Scenery->GetName(), Scenery->IsHidden() ? 1 : 0, Ground->IsRegistered() ? 1 : 0,
		Ground->IsVisible() ? 1 : 0, *GetNameSafe(VM));
}

