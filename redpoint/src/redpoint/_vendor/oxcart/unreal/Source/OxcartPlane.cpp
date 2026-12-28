#include "OxcartPlane.h"
#include "ProceduralMeshComponent.h"
#include "Camera/CameraComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "Kismet/GameplayStatics.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/FileHelper.h"
#include "Sockets.h"
#include "SocketSubsystem.h"
#include "IPAddress.h"
#include "Common/UdpSocketBuilder.h"
#include "UObject/ConstructorHelpers.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "HAL/PlatformMisc.h"
#include "Engine/EngineTypes.h"

AOxcartPlane::AOxcartPlane()
{
	PrimaryActorTick.bCanEverTick = true;
	Pivot = CreateDefaultSubobject<USceneComponent>(TEXT("Pivot"));
	RootComponent = Pivot;
	Body = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("Body"));
	Body->SetupAttachment(Pivot);
	Body->bUseAsyncCooking = true;
	Cam = CreateDefaultSubobject<UCameraComponent>(TEXT("Cam"));
	Cam->SetupAttachment(Pivot);
	Cam->SetFieldOfView(80.f);
	Ramp = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("Ramp"));
	static ConstructorHelpers::FObjectFinder<UStaticMesh> Cube(TEXT("/Engine/BasicShapes/Cube.Cube"));
	if (Cube.Succeeded()) Ramp->SetStaticMesh(Cube.Object);
	Ramp->SetupAttachment(Pivot);
}

void AOxcartPlane::BeginPlay()
{
	Super::BeginPlay();
	FParse::Value(FCommandLine::Get(), TEXT("OxcartScale="), ScaleF);
	ScaleF = FMath::Clamp(ScaleF, 0.2f, 20.f);
	RampLengthCm *= ScaleF; RampBaseHeightCm *= ScaleF; BellyBelowCgCm *= ScaleF;
	// locate the aircraft STL: command line, then environment, then search upwards for assets/edf_demo_assembly.stl
	{
		FString Arg;
		if (FParse::Value(FCommandLine::Get(), TEXT("OxcartStl="), Arg) && !Arg.IsEmpty()) StlPath = Arg;
		else if (StlPath.IsEmpty()) StlPath = FPlatformMisc::GetEnvironmentVariable(TEXT("OXCART_STL"));
		if (StlPath.IsEmpty() || !FPaths::FileExists(StlPath))
		{
			FString Dir = FPaths::ConvertRelativePathToFull(FPaths::ProjectDir());
			for (int32 i = 0; i < 10 && !Dir.IsEmpty(); ++i, Dir = FPaths::GetPath(Dir))
			{
				const FString A = FPaths::Combine(Dir, TEXT("assets/edf_demo_assembly.stl")), B = FPaths::Combine(Dir, TEXT("software/Simulation/assets/edf_demo_assembly.stl"));
				if (FPaths::FileExists(A)) { StlPath = A; break; }
				if (FPaths::FileExists(B)) { StlPath = B; break; }
			}
		}
	}
	if (!BuildMeshFromStl()) UE_LOG(LogTemp, Error, TEXT("Oxcart: could not load STL '%s'"), *StlPath);

	// Home = real ground. Trace down through everything and take the LOWEST blocking surface that is near sea level
	// (a single trace hit a floating sky/cloud mesh at 150 m). Falls back to z = 0.
	{
		TArray<FHitResult> Hits;
		GetWorld()->LineTraceMultiByChannel(Hits, FVector(0, 0, 500000), FVector(0, 0, -500000), ECC_Visibility);
		float Lowest = 0.f; bool bFound = false;
		for (const FHitResult& H : Hits)
		{
			UE_LOG(LogTemp, Display, TEXT("Oxcart: ground trace hit z=%.0f on %s"), H.ImpactPoint.Z, *GetNameSafe(H.GetActor()));
			if (!bFound || H.ImpactPoint.Z < Lowest) { Lowest = H.ImpactPoint.Z; bFound = true; }
		}
		HomeCm = FVector(0, 0, (bFound && FMath::Abs(Lowest) < 3000.f) ? Lowest : 0.f);
	}

	BuildTerrain();

	const float A = FMath::DegreesToRadians(RampAngleDeg);
	const FVector Dir(0.f, FMath::Cos(A), FMath::Sin(A));
	const FVector Start = HomeCm + FVector(0, 0, RampBaseHeightCm - BellyBelowCgCm);
	Ramp->SetUsingAbsoluteLocation(true); Ramp->SetUsingAbsoluteRotation(true); Ramp->SetUsingAbsoluteScale(true);
	Ramp->SetWorldLocationAndRotation(Start + Dir * (RampLengthCm * 0.5f) - FVector(0, 0, 2.f), FRotator(RampAngleDeg, 90.f, 0.f));
	Ramp->SetWorldScale3D(FVector(RampLengthCm / 100.f, 0.4f, 0.04f));
	Ramp->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	if (UMaterialInterface* M = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial")))
	{
		UMaterialInstanceDynamic* RM = UMaterialInstanceDynamic::Create(M, this);
		RM->SetVectorParameterValue(TEXT("Color"), FLinearColor(0.35f, 0.25f, 0.12f));
		Ramp->SetMaterial(0, RM);
	}

	Sock = FUdpSocketBuilder(TEXT("OxcartViz")).AsNonBlocking().AsReusable().BoundToPort(ListenPort).WithReceiveBufferSize(1 << 20).Build();
	CapSock = FUdpSocketBuilder(TEXT("OxcartCaptions")).AsNonBlocking().AsReusable().BoundToPort(9006).WithReceiveBufferSize(1 << 16).Build();
	if (ISocketSubsystem* SS = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM))
	{
		CtlSock = SS->CreateSocket(NAME_DGram, TEXT("OxcartCtl"), false);
		CtlAddr = SS->CreateInternetAddr();
		bool bOk = false; CtlAddr->SetIp(TEXT("127.0.0.1"), bOk); CtlAddr->SetPort(ControlPort);
	}
	UE_LOG(LogTemp, Display, TEXT("Oxcart: listen %d %s, control -> %d, home z=%.0f cm"), ListenPort, Sock ? TEXT("ok") : TEXT("FAILED"), ControlPort, HomeCm.Z);
	SetActorLocation(HomeCm + FVector(0, 0, 15000.f));   // demo altitude until live packets arrive
}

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
	bool OnAirstrip(float x, float y) { return FMath::Abs(x) < 30.f && y > -120.f && y < 420.f; }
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

void AOxcartPlane::BuildTerrain()
{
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
	Ground = NewObject<UProceduralMeshComponent>(this);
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
	Ground->SetWorldLocation(FVector(0, 0, HomeCm.Z + 0.3f));
	Ground->SetCollisionEnabled(ECollisionEnabled::NoCollision); Ground->SetCastShadow(false);

	// ---- instanced trees and buildings
	UStaticMesh* Cone = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cone.Cone"));
	UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
	UMaterialInterface* BM = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
	auto MakeISM = [&](UStaticMesh* M, const FLinearColor& Col) -> UInstancedStaticMeshComponent*
	{
		UInstancedStaticMeshComponent* I = NewObject<UInstancedStaticMeshComponent>(this);
		I->SetStaticMesh(M); I->SetMobility(EComponentMobility::Movable); I->RegisterComponent();
		I->SetUsingAbsoluteLocation(true); I->SetUsingAbsoluteRotation(true); I->SetUsingAbsoluteScale(true);
		I->SetWorldLocation(FVector::ZeroVector);
		I->SetCollisionEnabled(ECollisionEnabled::NoCollision); I->SetCastShadow(false);
		if (BM) { UMaterialInstanceDynamic* MI = UMaterialInstanceDynamic::Create(BM, this); MI->SetVectorParameterValue(TEXT("Color"), Col); I->SetMaterial(0, MI); }
		return I;
	};
	if (!Cone || !Cube) return;
	UInstancedStaticMeshComponent* Trees = MakeISM(Cone, FLinearColor(0.05f, 0.20f, 0.06f));
	UInstancedStaticMeshComponent* Pines = MakeISM(Cone, FLinearColor(0.10f, 0.28f, 0.09f));
	UInstancedStaticMeshComponent* WallsW = MakeISM(Cube, FLinearColor(0.85f, 0.83f, 0.78f));
	UInstancedStaticMeshComponent* WallsT = MakeISM(Cube, FLinearColor(0.62f, 0.50f, 0.36f));
	UInstancedStaticMeshComponent* WallsG = MakeISM(Cube, FLinearColor(0.50f, 0.52f, 0.55f));
	UInstancedStaticMeshComponent* Roofs = MakeISM(Cube, FLinearColor(0.55f, 0.15f, 0.10f));
	const FVector Z0(0, 0, HomeCm.Z);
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
		const FTransform Tf(FRotator::ZeroRotator, FVector(px, py, h + hh * 0.5f) * 100.0 + Z0, FVector(w, w, hh) * 0.01f);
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
		((Rand01(cx, cy + 6) < 0.6f) ? WWt : WTt).Add(FTransform(Yaw, FVector(px, py, h + wh * 0.5f) * 100.0 + Z0, FVector(w, d, wh) * 0.01f));
		RoofT.Add(FTransform(Yaw, FVector(px, py, h + wh + 0.5f) * 100.0 + Z0, FVector(w + 1.f, d + 1.f, 1.f) * 0.01f));
	}
	// a small town south-west of the field
	for (int32 a = 0; a < 7; ++a) for (int32 b2 = 0; b2 < 7; ++b2)
	{
		if (Rand01(a + 200, b2 + 200) > 0.8f) continue;
		const float px = -1050.f + a * 48.f, py = -650.f + b2 * 48.f;
		const float h = TerrainH(px, py), bh = 7.f + 20.f * FMath::Pow(Rand01(a, b2 + 40), 2.f);
		WGt.Add(FTransform(FRotator::ZeroRotator, FVector(px, py, h + bh * 0.5f) * 100.0 + Z0, FVector(18.f + 8.f * Rand01(a + 1, b2), 18.f + 8.f * Rand01(a, b2 + 1), bh) * 0.01f));
	}
	Trees->AddInstances(TreeT, false, true); Pines->AddInstances(PineT, false, true);
	WallsW->AddInstances(WWt, false, true); WallsT->AddInstances(WTt, false, true); WallsG->AddInstances(WGt, false, true); Roofs->AddInstances(RoofT, false, true);
	UE_LOG(LogTemp, Display, TEXT("Oxcart: terrain built: %d quads, %d trees, %d houses, %d town buildings"), Q * Q, TreeT.Num() + PineT.Num(), WWt.Num() + WTt.Num(), WGt.Num());
}


void AOxcartPlane::EndPlay(const EEndPlayReason::Type Reason)
{
	if (Sock) { Sock->Close(); delete Sock; Sock = nullptr; }
	if (CtlSock) { CtlSock->Close(); delete CtlSock; CtlSock = nullptr; }
	if (CapSock) { CapSock->Close(); delete CapSock; CapSock = nullptr; }
	Super::EndPlay(Reason);
}

bool AOxcartPlane::BuildMeshFromStl()
{
	TArray<uint8> Data;
	if (!FFileHelper::LoadFileToArray(Data, *StlPath) || Data.Num() < 84) return false;
	const uint32 NumTris = *reinterpret_cast<const uint32*>(Data.GetData() + 80);
	if (Data.Num() < 84 + int64(NumTris) * 50) return false;

	TArray<FVector> Verts; TArray<int32> Tris; TArray<FVector> Normals;
	TArray<FVector> FaceN; FaceN.Reserve(NumTris);       // area-weighted face normals (UE space)
	Verts.Reserve(NumTris * 3); Tris.Reserve(NumTris * 3);
	const uint8* P = Data.GetData() + 84;
	// STL (mm; x aft, y right, z up; right-handed) -> UE (cm; x fwd, y right, z up; left-handed): x is mirrored, vertex order kept.
	auto ToUE = [&](const float* V) { return FVector(-(V[0] - CgStlMm.X) * 0.1, (V[1] - CgStlMm.Y) * 0.1, (V[2] - CgStlMm.Z) * 0.1); };
	for (uint32 i = 0; i < NumTris; ++i, P += 50)
	{
		const float* F = reinterpret_cast<const float*>(P);
		const FVector N(-F[0], F[1], F[2]);
		for (int k = 0; k < 3; ++k) { Tris.Add(Verts.Num()); Verts.Add(ToUE(F + 3 + 3 * k)); }
		const int32 n = Verts.Num();
		const FVector C = FVector::CrossProduct(Verts[n - 2] - Verts[n - 3], Verts[n - 1] - Verts[n - 3]);
		FaceN.Add(N.GetSafeNormal() * C.Size());          // direction from the file, weight = 2 * area
	}

	// Smooth shading: average the normals of faces sharing a position, but only across gentle edges (< 40 deg),
	// so panel lines and sharp edges stay crisp.
	TMap<FIntVector, TArray<int32>> Buckets; Buckets.Reserve(Verts.Num() / 3);
	auto Key = [](const FVector& V) { return FIntVector(FMath::RoundToInt(V.X * 50.0), FMath::RoundToInt(V.Y * 50.0), FMath::RoundToInt(V.Z * 50.0)); };
	for (int32 v = 0; v < Verts.Num(); ++v) Buckets.FindOrAdd(Key(Verts[v])).Add(v / 3);
	Normals.SetNumUninitialized(Verts.Num());
	const float CosLimit = FMath::Cos(FMath::DegreesToRadians(40.f));
	for (int32 v = 0; v < Verts.Num(); ++v)
	{
		const FVector Fn = FaceN[v / 3].GetSafeNormal();
		FVector Sum = FVector::ZeroVector;
		for (int32 T : Buckets[Key(Verts[v])])
		{
			if (FVector::DotProduct(FaceN[T].GetSafeNormal(), Fn) > CosLimit) Sum += FaceN[T];
		}
		Normals[v] = Sum.IsNearlyZero() ? Fn : Sum.GetSafeNormal();
	}

	Body->CreateMeshSection(0, Verts, Tris, Normals, TArray<FVector2D>(), TArray<FColor>(), TArray<FProcMeshTangent>(), false);
	if (UMaterialInterface* M = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial")))
	{
		BodyMat = UMaterialInstanceDynamic::Create(M, this);
		BodyMat->SetVectorParameterValue(TEXT("Color"), PlaneColor);
		Body->SetMaterial(0, BodyMat);
	}
	else Body->SetMaterial(0, UMaterial::GetDefaultMaterial(MD_Surface));
	Body->SetRelativeScale3D(FVector(ScaleF));
	UE_LOG(LogTemp, Display, TEXT("Oxcart: loaded %u triangles (smoothed), scale %.2f"), NumTris, ScaleF);
	return true;
}

bool AOxcartPlane::ReceiveLatest()
{
	if (!Sock) return false;
	uint32 Size; bool Got = false;
	while (Sock->HasPendingData(Size))
	{
		TArray<uint8> Buf; Buf.SetNumUninitialized(FMath::Min<uint32>(Size, 65507u)); int32 Read = 0;
		if (!Sock->Recv(Buf.GetData(), Buf.Num(), Read) || Read < 52) continue;
		float Tmp[12]; FMemory::Memcpy(Tmp, Buf.GetData(), sizeof(Tmp));
		bool bFin = true; for (float V : Tmp) bFin &= FMath::IsFinite(V) && FMath::Abs(V) < 1e6f;
		if (!bFin) continue;   // ignore corrupt packets
		FMemory::Memcpy(Pkt, Tmp, sizeof(Pkt));
		FMemory::Memcpy(&PktPhase, Buf.GetData() + sizeof(Pkt), sizeof(int32));
		Got = true;
		const double Local = GetWorld()->GetTimeSeconds();
		if (Buffer.Num() && Pkt[0] < Buffer.Last().T) { Buffer.Reset(); ClockOffset = 1e9; }   // sim restarted
		ClockOffset = FMath::Min(ClockOffset + 0.0002, Local - Pkt[0]);
		FSample S;
		S.T = Pkt[0];
		S.P = FVector(Pkt[1], Pkt[2], -Pkt[3]) * 100.0;
		S.Q = FRotator(FMath::RadiansToDegrees(Pkt[5]), FMath::RadiansToDegrees(Pkt[6]), FMath::RadiansToDegrees(Pkt[4])).Quaternion();
		Buffer.Add(S);
		if (Buffer.Num() > 120) Buffer.RemoveAt(0, Buffer.Num() - 120);
	}
	if (Got) LastPacketTime = GetWorld()->GetTimeSeconds();
	return Got;
}

namespace
{
	struct FStep { float Duration; float RollRate; float PitchRate; };
	const FStep Script[] = { {3.f, 0, 0}, {360.f / 70.f, 0, 70}, {2.f, 0, 0}, {2.f, 180, 0}, {2.f, 0, 0}, {180.f / 70.f, 0, 70}, {1.f, 180, 0}, {1.f, 0, 0}, {1.f, 180, 0}, {180.f / 70.f, 0, 70} };
}

void AOxcartPlane::TickDemo(float Dt)
{
	float Total = 0; for (const FStep& S : Script) Total += S.Duration;
	float T = FMath::Fmod(ManeuverTime, Total); ManeuverTime += Dt;
	float Roll = 0, Pitch = 0;
	for (const FStep& S : Script) { if (T < S.Duration) { Roll = S.RollRate; Pitch = S.PitchRate; break; } T -= S.Duration; }
	Rot = (Rot * FRotator(Pitch * Dt, 0.f, Roll * Dt).Quaternion()).GetNormalized();
	AddActorWorldOffset(Rot.GetForwardVector() * CircleSpeedCmS * Dt);
}

void AOxcartPlane::TickInput(float Dt)
{
	APlayerController* PC = UGameplayStatics::GetPlayerController(this, 0);
	if (!PC) return;
	auto Down = [&](const FKey& K) { return PC->IsInputKeyDown(K); };
	auto Edge = [&](const FKey& K) { const bool D = Down(K); bool& Pv = PrevKeys.FindOrAdd(K); const bool E = D && !Pv; Pv = D; return E; };
	auto Approach = [&](float& V, float Target, float Rate) { V = FMath::FInterpConstantTo(V, Target, Dt, Rate); };

	const float Ail = (Down(EKeys::Right) ? 1.f : 0.f) - (Down(EKeys::Left) ? 1.f : 0.f);
	float Ele = (Down(EKeys::Down) ? 1.f : 0.f) - (Down(EKeys::Up) ? 1.f : 0.f);        // Up = push (nose down), Down = pull (nose up)
	if (bInvertPitch) Ele = -Ele;
	const float Rud = (Down(EKeys::D) ? 1.f : 0.f) - (Down(EKeys::A) ? 1.f : 0.f);
	Approach(CmdAil, Ail, Ail != 0.f ? 2.2f : 14.f);
	Approach(CmdEle, Ele, Ele != 0.f ? 2.2f : 14.f);
	Approach(CmdRud, Rud, Rud != 0.f ? 3.f : 14.f);
	if (Down(EKeys::W)) CmdThr += 0.5f * Dt;
	if (Down(EKeys::S)) CmdThr -= 0.5f * Dt;
	if (Down(EKeys::LeftShift)) CmdThr = 1.f;
	if (Down(EKeys::LeftControl)) CmdThr = 0.f;
	CmdThr = FMath::Clamp(CmdThr, 0.f, 1.f);
	if (Down(EKeys::PageUp)) Trim += 0.1f * Dt;
	if (Down(EKeys::PageDown)) Trim -= 0.1f * Dt;
	Trim = FMath::Clamp(Trim, -0.5f, 0.5f);
	if (Edge(EKeys::X)) { CmdAil = CmdEle = CmdRud = 0.f; Trim = 0.f; }   // recenter everything
	if (Edge(EKeys::F)) bAssist = !bAssist;
	if (Edge(EKeys::I)) bInvertPitch = !bInvertPitch;
	if (Edge(EKeys::C)) CamMode = (CamMode + 1) % 4;
	{
		static const FKey Digits[8] = { EKeys::One, EKeys::Two, EKeys::Three, EKeys::Four, EKeys::Five, EKeys::Six, EKeys::Seven, EKeys::Eight };
		for (int32 i = 0; i < 8; ++i) if (Edge(Digits[i])) { CmdKey = i + 1; CmdKeyHold = 0.4f; }
		if (Edge(EKeys::N)) { CmdKey = 20; CmdKeyHold = 0.4f; }
		if (Edge(EKeys::L)) { CmdKey = 21; CmdKeyHold = 0.4f; }
		if (Edge(EKeys::H)) { CmdKey = 22; CmdKeyHold = 0.4f; }
		CmdKeyHold -= Dt; if (CmdKeyHold <= 0.f) CmdKey = 0;
	}
	bLaunchEdge = Edge(EKeys::SpaceBar);
	bResetEdge = Edge(EKeys::R);
	if (bResetEdge) { CmdThr = 0.f; Trim = 0.f; }
}

void AOxcartPlane::SendControls()
{
	if (!CtlSock || !CtlAddr.IsValid()) return;
	struct { float C[4]; int32 Flags[4]; } P;
	P.C[0] = CmdAil; P.C[1] = FMath::Clamp(CmdEle + Trim, -1.f, 1.f); P.C[2] = CmdRud; P.C[3] = CmdThr;
	P.Flags[0] = bAssist ? 1 : 0; P.Flags[1] = bLaunchEdge ? 1 : 0; P.Flags[2] = bResetEdge ? 1 : 0; P.Flags[3] = CmdKey;
	int32 Sent = 0; CtlSock->SendTo(reinterpret_cast<const uint8*>(&P), sizeof(P), Sent, *CtlAddr);
}

void AOxcartPlane::ApplyCamera(float Dt)
{
	const FVector P = GetActorLocation();
	if (CamMode == 2)    // cockpit / FPV: camera on the nose, looking along the body axis
	{
		Cam->SetWorldLocationAndRotation(P + Rot.RotateVector(FVector(34.f, 0.f, 9.f) * ScaleF), Rot.Rotator());
		return;
	}
	const float Dist[] = { 300.f, 160.f, 0.f, 900.f };
	const float D = Dist[CamMode] * ScaleF;
	FwdSmooth = FMath::Lerp(FwdSmooth, Rot.GetForwardVector(), FMath::Clamp(Dt * 3.f, 0.f, 1.f)).GetSafeNormal();
	const FVector Target = P - FwdSmooth * D + FVector(0, 0, D * 0.3f);
	CamPos = CamPos.IsZero() ? Target : FMath::VInterpTo(CamPos, Target, Dt, 8.f);
	CamPos.Z = FMath::Max(CamPos.Z, HomeCm.Z + 60.0 * ScaleF);   // never put the camera underground
	Cam->SetWorldLocationAndRotation(CamPos, (P - CamPos).Rotation());
}

void AOxcartPlane::ReceiveCaptions()
{
	if (!CapSock) return;
	uint32 Size;
	while (CapSock->HasPendingData(Size))
	{
		TArray<uint8> Buf; Buf.SetNumUninitialized(FMath::Min<uint32>(Size, 1024u) + 1); int32 Read = 0;
		if (!CapSock->Recv(Buf.GetData(), Buf.Num() - 1, Read) || Read <= 0) continue;
		Buf[Read] = 0;
		FString S = FString(UTF8_TO_TCHAR(reinterpret_cast<const char*>(Buf.GetData())));
		bCaptionBig = S.StartsWith(TEXT("# ")); if (bCaptionBig) S = S.RightChop(2);
		Captions.Add(S); if (Captions.Num() > 5) Captions.RemoveAt(0);
		CaptionTime = GetWorld()->GetTimeSeconds();
	}
}

void AOxcartPlane::Tick(float Dt)
{
	Super::Tick(Dt);
	ReceiveCaptions();
	ReceiveLatest();
	TickInput(Dt);
	SendControls();
	const double Now = GetWorld()->GetTimeSeconds();
	bLive = (Now - LastPacketTime) < 0.5;
	if (bLive) bEverLive = true;
	if (bLive && Buffer.Num())
	{
		const double Tr = (Now - ClockOffset) - PlaybackDelayS;
		int32 i = 0;
		while (i + 1 < Buffer.Num() && Buffer[i + 1].T <= Tr) ++i;
		FSample S = Buffer[i];
		if (i + 1 < Buffer.Num() && Tr > Buffer[i].T)
		{
			const double A = FMath::Clamp((Tr - Buffer[i].T) / FMath::Max(1e-4, Buffer[i + 1].T - Buffer[i].T), 0.0, 1.0);
			S.P = FMath::Lerp(Buffer[i].P, Buffer[i + 1].P, A);
			S.Q = FQuat::Slerp(Buffer[i].Q, Buffer[i + 1].Q, A);
		}
		SetActorLocation(HomeCm + S.P);
		Rot = S.Q;
	}
	else if (bAcrobatics && !bEverLive) TickDemo(Dt);   // scripted demo only before the sim has ever connected; afterwards hold the last pose
	Pivot->SetWorldRotation(Rot);
	ApplyCamera(Dt);
}
