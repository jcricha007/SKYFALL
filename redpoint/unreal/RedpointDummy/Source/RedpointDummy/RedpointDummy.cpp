#include "RedpointDummy.h"
#include "Modules/ModuleManager.h"
#include "Components/StaticMeshComponent.h"
#include "Camera/CameraComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/DirectionalLight.h"
#include "Engine/SkyLight.h"
#include "Components/SkyLightComponent.h"
#include "Engine/World.h"
#include "Engine/Engine.h"
#include "GameFramework/PlayerController.h"
#include "Sockets.h"
#include "SocketSubsystem.h"
#include "Common/UdpSocketBuilder.h"
#include "Interfaces/IPv4/IPv4Address.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "UObject/ConstructorHelpers.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "InputCoreTypes.h"

IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, RedpointDummy, "RedpointDummy");

ARedpointDummyPawn::ARedpointDummyPawn() {
    PrimaryActorTick.bCanEverTick=true;
    RootComponent=CreateDefaultSubobject<USceneComponent>(TEXT("AircraftRoot"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> Cube(TEXT("/Engine/BasicShapes/Cube.Cube"));
    auto Part=[&](const TCHAR* Name,FVector Position,FVector Scale) {
        auto* Mesh=CreateDefaultSubobject<UStaticMeshComponent>(Name);
        Mesh->SetupAttachment(RootComponent);
        Mesh->SetStaticMesh(Cube.Object);
        Mesh->SetRelativeLocation(Position); Mesh->SetRelativeScale3D(Scale);
        Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    };
    // Stylized 2 m wingspan aircraft; display geometry is not an aerodynamic model.
    Part(TEXT("Fuselage"),FVector(0,0,0),FVector(1.8,.18,.18));
    Part(TEXT("Wing"),FVector(0,0,5),FVector(.35,2,.06));
    Part(TEXT("Tailplane"),FVector(-65,0,8),FVector(.25,.7,.04));
    Part(TEXT("Fin"),FVector(-65,0,23),FVector(.25,.04,.35));
    Part(TEXT("Nose"),FVector(95,0,0),FVector(.2,.25,.25));
    Camera=CreateDefaultSubobject<UCameraComponent>(TEXT("ChaseCamera"));
    Camera->SetupAttachment(RootComponent); Camera->FieldOfView=75;
}
void ARedpointDummyPawn::BeginPlay() {
    Super::BeginPlay();
    FString Bind=TEXT("127.0.0.1");
    FParse::Value(FCommandLine::Get(),TEXT("RedpointBind="),Bind);
    FIPv4Address Address;
    if (!FIPv4Address::Parse(Bind,Address)) { Link=TEXT("INVALID RedpointBind ADDRESS"); return; }
    Socket=FUdpSocketBuilder(TEXT("RedpointPose")).AsNonBlocking().BoundToAddress(Address).BoundToPort(9003).WithReceiveBufferSize(262144);
    if (!Socket) Link=TEXT("UDP BIND FAILED - CLOSE OTHER VIEWER");
    SetActorLocation(FVector(0,0,100));
}
void ARedpointDummyPawn::Tick(float Dt) {
    Super::Tick(Dt);
    uint32 Pending=0;
    // Bound per-frame work. Drain old datagrams, apply only valid received poses.
    for (int Count=0; Socket && Count<256 && Socket->HasPendingData(Pending); ++Count) {
        uint8 Bytes[2048]; int32 Read=0;
        if (!Socket->Recv(Bytes,sizeof(Bytes),Read)) break;
        if (Read!=52) { ++Rejected; continue; }
        float V[12]; int32 Phase;
        FMemory::Memcpy(V,Bytes,48); FMemory::Memcpy(&Phase,Bytes+48,4);
        bool Valid=Phase>=0 && Phase<=3 && V[0]>=0;
        for (float Value:V) Valid=Valid && FMath::IsFinite(Value);
        if (!Valid) { ++Rejected; continue; }
        SimTime=V[0]; Altitude=-V[3]; Airspeed=V[7]; ++Packets;
        LastArrival=FPlatformTime::Seconds(); Link=TEXT("LIVE POSE STREAM");
        // Protocol: little-endian 12 float32 + int32, SI NED, Euler radians.
        // Unreal: X north, Y east, Z up, centimetres. +1 m is visual gear clearance.
        SetActorLocationAndRotation(FVector(V[1]*100,V[2]*100,-V[3]*100+100),
            FRotator(FMath::RadiansToDegrees(V[5]),FMath::RadiansToDegrees(V[6]),FMath::RadiansToDegrees(V[4])));
    }
    if (Packets && FPlatformTime::Seconds()-LastArrival>1) Link=TEXT("STALE / STOPPED - POSE FROZEN");
    const FVector P=GetActorLocation();
    const FRotator Heading(0,GetActorRotation().Yaw,0);
    if (auto* PC=Cast<APlayerController>(GetController())) {
        if (PC->WasInputKeyJustPressed(EKeys::One)) CameraMode=0;
        if (PC->WasInputKeyJustPressed(EKeys::Two)) CameraMode=1;
        if (PC->WasInputKeyJustPressed(EKeys::Three)) CameraMode=2;
        if (PC->WasInputKeyJustPressed(EKeys::Four)) CameraMode=3;
    }
    const FVector Offsets[]={FVector(-1200,0,450),FVector(-500,350,160),FVector(-6000,1800,2500)};
    const FVector C=CameraMode==3 ? FVector(-12000,7000,1800) : P+Heading.RotateVector(Offsets[CameraMode]);
    Camera->SetWorldLocation(C); Camera->SetWorldRotation((P-C).Rotation());
}
void ARedpointDummyPawn::EndPlay(const EEndPlayReason::Type Reason) {
    if (Socket) { Socket->Close(); ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->DestroySocket(Socket); Socket=nullptr; }
    Super::EndPlay(Reason);
}
void ARedpointDummyHUD::DrawHUD() {
    Super::DrawHUD();
    auto* PC=GetOwningPlayerController();
    auto* P=PC?Cast<ARedpointDummyPawn>(PC->GetPawn()):nullptr;
    DrawText(TEXT("REDPOINT | ARDUPLANE DUMMY FLIGHT"),FLinearColor::Red,25,20,nullptr,1.4f);
    DrawText(TEXT("UNVALIDATED DEMO | Unreal visualization only | ArduPilot built-in dynamics"),FLinearColor::White,25,52);
    DrawText(TEXT("CAMERAS: 1 Chase | 2 Close | 3 Wide | 4 Ground"),FLinearColor::White,25,130);
    DrawText(TEXT("Scenery is visual only; aircraft motion requires the dummy-flight runner."),FLinearColor::White,25,152);
    if(P) {
        DrawText(P->Link,FLinearColor::Yellow,25,78);
        DrawText(FString::Printf(TEXT("t %.1f s  AGL %.1f m  AIRSPEED %.1f m/s  PACKETS %llu  REJECTED %llu"),
            P->SimTime,P->Altitude,P->Airspeed,static_cast<unsigned long long>(P->Packets),static_cast<unsigned long long>(P->Rejected)),FLinearColor::White,25,104);
    }
}
ARedpointDummyMode::ARedpointDummyMode() {
    DefaultPawnClass=ARedpointDummyPawn::StaticClass(); HUDClass=ARedpointDummyHUD::StaticClass();
}
void ARedpointDummyMode::StartPlay() {
    Super::StartPlay();
    BuildTerrain();
    UStaticMesh* Cube=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube"));
    UMaterialInterface* Material=LoadObject<UMaterialInterface>(nullptr,TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
    auto Block=[&](FVector Position,FVector Scale,FLinearColor Color) {
        auto* A=GetWorld()->SpawnActor<AStaticMeshActor>(Position,FRotator::ZeroRotator);
        if (!A) return;
        auto* Mesh=A->GetStaticMeshComponent();
        Mesh->SetMobility(EComponentMobility::Movable);
        Mesh->SetStaticMesh(Cube); A->SetActorScale3D(Scale); A->SetActorEnableCollision(false);
        if (Material) {
            auto* MI=UMaterialInstanceDynamic::Create(Material,A);
            MI->SetVectorParameterValue(TEXT("Color"),Color); Mesh->SetMaterial(0,MI);
        }
    };
    // North-aligned strip follows the dummy takeoff / landing approach. Metres -> cm.
    Block(FVector(12500,0,5),FVector(1150,24,.08),FLinearColor(.08,.09,.10));
    for (int I=-420;I<680;I+=30)
        Block(FVector(I*100,0,10),FVector(12,.6,.02),FLinearColor::White);
    auto* Sun=GetWorld()->SpawnActor<ADirectionalLight>(FVector(0,0,10000),FRotator(-35,-30,0));
    if (Sun) {
        auto* Light=Cast<UDirectionalLightComponent>(Sun->GetLightComponent());
        Light->SetMobility(EComponentMobility::Movable);
        Light->SetAtmosphereSunLight(true); Light->SetIntensity(75000.0f);
    }
    GetWorld()->SpawnActor<ASkyAtmosphere>();
    auto* Sky=GetWorld()->SpawnActor<ASkyLight>();
    if (Sky) {
        Sky->GetLightComponent()->SetMobility(EComponentMobility::Movable);
        Sky->GetLightComponent()->SetRealTimeCapture(true);
        Sky->GetLightComponent()->SetIntensity(1.0f);
    }
}
