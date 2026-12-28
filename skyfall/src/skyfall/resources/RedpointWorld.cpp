#include "RedpointWorld.h"
#include "RedpointGeoMath.h"
#include "RedpointWeatherMath.h"
#include "Cesium3DTileset.h"
#include "Cesium3DTilesetLoadFailureDetails.h"
#include "CesiumGeoreference.h"
#include "CesiumSunSky.h"
#include "CesiumGlobeAnchorComponent.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Misc/DateTime.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformTime.h"
#include "HAL/FileManager.h"
#include "Engine/World.h"
#include "DrawDebugHelpers.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "GameFramework/PlayerController.h"
#include "Camera/PlayerCameraManager.h"

URedpointWorld::URedpointWorld()
{
    PrimaryComponentTick.bCanEverTick = true;
}

bool URedpointWorld::Initialize()
{
    FString Path;
    if (!FParse::Value(FCommandLine::Get(), TEXT("RedpointWorld="), Path)) return false;
    Enabled = true;
    const auto Fail = [&](const TCHAR* Reason)
    {
        Display = Reason;
        UE_LOG(LogTemp, Error, TEXT("SKYFALL world: %s"), Reason);
        FPlatformMisc::RequestExit(false);
        return true;
    };
    FString Json;
    TSharedPtr<FJsonObject> Root;
    if (!FFileHelper::LoadFileToString(Json, *Path) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Json), Root) || !Root.IsValid())
        return Fail(TEXT("Cannot read scene configuration"));
    double Schema;
    FString Kind;
    const TSharedPtr<FJsonObject>* World = nullptr;
    const TSharedPtr<FJsonObject>* Home = nullptr;
    if (!Root->TryGetNumberField(TEXT("schema_version"), Schema) || Schema != 1 ||
        !Root->TryGetStringField(TEXT("kind"), Kind) || Kind != TEXT("redpoint-world") ||
        !Root->TryGetStringField(TEXT("session"), Session) || Session.Len() != 32 ||
        !Root->TryGetObjectField(TEXT("world"), World) || !Root->TryGetObjectField(TEXT("home"), Home))
        return Fail(TEXT("Unsupported scene configuration"));
    double Asset;
    FString Mode;
    if (!(*World)->TryGetStringField(TEXT("mode"), Mode) || Mode != TEXT("cesium-ion") ||
        !(*World)->TryGetNumberField(TEXT("ion_asset_id"), Asset) || !FMath::IsFinite(Asset) || Asset != FMath::FloorToDouble(Asset) || Asset < 1 || Asset > 9007199254740991.0 ||
        !(*World)->TryGetNumberField(TEXT("origin_height_ellipsoid_m"), Height) || !FMath::IsFinite(Height) ||
        !(*Home)->TryGetNumberField(TEXT("lat"), Latitude) || !FMath::IsFinite(Latitude) || FMath::Abs(Latitude) > 85 ||
        !(*Home)->TryGetNumberField(TEXT("lon"), Longitude) || !FMath::IsFinite(Longitude) || FMath::Abs(Longitude) > 180)
        return Fail(TEXT("Invalid geographic origin or asset"));
    (*World)->TryGetStringField(TEXT("site_id"), Site);
    Root->TryGetStringField(TEXT("playback"), Playback);
    StatePath = FPaths::Combine(FPaths::GetPath(Path), TEXT("viewer-state.json"));
    FString Token = FPlatformMisc::GetEnvironmentVariable(TEXT("SKYFALL_CESIUM_ION_TOKEN"));
    if (Token.IsEmpty()) Token = FPlatformMisc::GetEnvironmentVariable(TEXT("REDPOINT_CESIUM_ION_TOKEN"));
    if (Token.IsEmpty()) return Fail(TEXT("Cesium ion token is missing"));
    ACesiumGeoreference* Geo = GetWorld()->SpawnActor<ACesiumGeoreference>();
    if (!Geo) return Fail(TEXT("Cannot create Cesium georeference"));
    Georeference = Geo;
    Geo->SetOriginLongitudeLatitudeHeight(FVector(Longitude, Latitude, Height));
    // Fixed, local georeference. No camera-driven origin rebasing in this increment.
    ACesium3DTileset* Tiles = GetWorld()->SpawnActor<ACesium3DTileset>();
    if (!Tiles) return Fail(TEXT("Cannot create Cesium tileset"));
    Tileset = Tiles;
    Tiles->SetGeoreference(TSoftObjectPtr<ACesiumGeoreference>(Geo));
    Tiles->ShowCreditsOnScreen = true;
    Tiles->SetCreatePhysicsMeshes(false);
    Tiles->SetIonAccessToken(Token);
    Tiles->SetIonAssetID(static_cast<int64>(Asset));
    OnCesium3DTilesetLoadFailure.AddUObject(this, &URedpointWorld::LoadFailed);
    ACesiumSunSky* Sky = GetWorld()->SpawnActor<ACesiumSunSky>();
    if (!Sky) return Fail(TEXT("Cannot create Cesium SunSky"));
    Sky->GlobeAnchor->SetGeoreference(Geo);
    Sky->EstimateTimeZoneForLongitude(Longitude);
    const TSharedPtr<FJsonObject>* Weather = nullptr;
    if (Root->TryGetObjectField(TEXT("weather_visuals"), Weather))
    {
        double WeatherSchema;
        FString Sample, Policy;
        FDateTime Stamp;
        if (!(*Weather)->TryGetNumberField(TEXT("schema_version"), WeatherSchema) || (WeatherSchema != 1 && WeatherSchema != 2 && WeatherSchema != 3) ||
            !(*Weather)->TryGetStringField(TEXT("sample_utc"), Sample) || !Sample.EndsWith(TEXT("Z")) ||
            !FDateTime::ParseIso8601(*Sample, Stamp) ||
            !(*Weather)->TryGetStringField(TEXT("time_policy"), Policy) || Policy != TEXT("frozen-selected-hour"))
            return Fail(TEXT("Invalid frozen weather visual time"));
        // Use UTC directly. No wall-clock updates or daylight-saving corrections.
        Sky->Year = Stamp.GetYear(); Sky->Month = Stamp.GetMonth(); Sky->Day = Stamp.GetDay();
        Sky->TimeZone = 0.0;
        Sky->UseDaylightSavingTime = false;
        Sky->SolarTime = Stamp.GetHour() + Stamp.GetMinute() / 60.0 + Stamp.GetSecond() / 3600.0;
        Sky->UpdateSun();
        WeatherLabel = FString::Printf(TEXT(" | frozen sun %s | weather effects: metadata only"), *Sample);
        // Old checksummed v1 recordings deliberately retain their sun-only behavior.
        if (WeatherSchema >= 2)
        {
            WindAnimation = WeatherSchema == 3;
            if (!InitializeWeatherEffects(*Weather)) return Fail(TEXT("Invalid native weather effects"));
            WeatherLabel = FString::Printf(TEXT(" | frozen sun %s | approximate native weather; missing fields unavailable"), *Sample);
        }
    }
    const TSharedPtr<FJsonObject>* Environment = nullptr;
    if (Root->TryGetObjectField(TEXT("flight_environment"), Environment))
    {
        double Temperature, Pressure;
        if (!(*Environment)->TryGetNumberField(TEXT("temperature_offset_c"), Temperature) ||
            !(*Environment)->TryGetNumberField(TEXT("pressure_sl_pa"), Pressure) ||
            !FMath::IsFinite(Temperature) || !FMath::IsFinite(Pressure))
            return Fail(TEXT("Invalid physical atmosphere"));
        PhysicsLabel = FString::Printf(TEXT(" | physics: dT %.1f C, %.0f Pa"), Temperature, Pressure);
        const TSharedPtr<FJsonObject>* Terrain = nullptr;
        if ((*Environment)->TryGetObjectField(TEXT("terrain"), Terrain))
        {
            const TArray<TSharedPtr<FJsonValue>> *North = nullptr, *East = nullptr, *Heights = nullptr;
            if (!(*Terrain)->TryGetArrayField(TEXT("north_m"), North) ||
                !(*Terrain)->TryGetArrayField(TEXT("east_m"), East) ||
                !(*Terrain)->TryGetArrayField(TEXT("values"), Heights) ||
                North->Num() < 2 || East->Num() < 2 || North->Num() > 200 || East->Num() > 200 ||
                North->Num() * East->Num() > 4096 || Heights->Num() != North->Num())
                return Fail(TEXT("Invalid physical terrain grid"));
            TArray<FVector> Vertices;
            for (int32 I = 0; I < North->Num(); ++I)
            {
                const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
                if (!(*Heights)[I]->TryGetArray(Row) || Row->Num() != East->Num())
                    return Fail(TEXT("Invalid physical terrain row"));
                for (int32 J = 0; J < East->Num(); ++J)
                {
                    double N, E, Z;
                    if (!(*North)[I]->TryGetNumber(N) || !(*East)[J]->TryGetNumber(E) ||
                        !(*Row)[J]->TryGetNumber(Z) || !FMath::IsFinite(N) || !FMath::IsFinite(E) || !FMath::IsFinite(Z))
                        return Fail(TEXT("Nonfinite physical terrain vertex"));
                    Vertices.Add(Position(FVector(N * 100, E * 100, Z * 100)));
                }
            }
            for (int32 I = 0; I < North->Num(); ++I)
                for (int32 J = 0; J < East->Num(); ++J)
                {
                    const int32 Index = I * East->Num() + J;
                    if (I + 1 < North->Num()) { PhysicsLines.Add(Vertices[Index]); PhysicsLines.Add(Vertices[Index + East->Num()]); }
                    if (J + 1 < East->Num()) { PhysicsLines.Add(Vertices[Index]); PhysicsLines.Add(Vertices[Index + 1]); }
                }
            PhysicsLabel += TEXT(" | green grid = physical terrain");
        }
    }
    // Cesium's own credit widget remains visible independently of hide-HUD.
    const TArray<TSharedPtr<FJsonValue>>* Markers = nullptr;
    if (Root->TryGetArrayField(TEXT("mission_markers"), Markers))
    {
        for (const auto& Value : *Markers)
        {
            const TSharedPtr<FJsonObject>* Item = nullptr;
            double Lon, Lat, H, Seq;
            if (MarkerLLH.Num() >= 2048 || !Value->TryGetObject(Item) ||
                !(*Item)->TryGetNumberField(TEXT("longitude"), Lon) ||
                !(*Item)->TryGetNumberField(TEXT("latitude"), Lat) ||
                !(*Item)->TryGetNumberField(TEXT("height_ellipsoid_m"), H) ||
                !(*Item)->TryGetNumberField(TEXT("sequence"), Seq) ||
                !FMath::IsFinite(Lon) || !FMath::IsFinite(Lat) || !FMath::IsFinite(H))
                return Fail(TEXT("Invalid mission marker"));
            MarkerLLH.Add(FVector(Lon, Lat, H));
        }
    }
    WriteState(TEXT("streaming"), 0);
    return true;
}

FVector URedpointWorld::Position(const FVector& NEU) const
{
    const ACesiumGeoreference* Geo = Cast<ACesiumGeoreference>(Georeference.Get());
    if (!Geo) return FVector::ZeroVector;
    const auto P = RedpointGeoMath::Position(Latitude, Longitude, Height, NEU.X / 100.0, NEU.Y / 100.0, -NEU.Z / 100.0);
    return Geo->TransformLongitudeLatitudeHeightPositionToUnreal(FVector(P.Longitude, P.Latitude, P.Height));
}

FQuat URedpointWorld::Rotation(const FQuat& NEU, const FVector& Location) const
{
    const ACesiumGeoreference* Geo = Cast<ACesiumGeoreference>(Georeference.Get());
    if (!Geo) return FQuat::Identity;
    // Source body axes are forward/right/up. N/E/up -> E/S/up is a -90 deg
    // heading rotation; Cesium then accounts for the local tangent basis.
    const FRotator R = NEU.Rotator();
    return Geo->TransformEastSouthUpRotatorToUnreal(
        FRotator(R.Pitch, RedpointGeoMath::EastSouthUpYaw(R.Yaw), R.Roll), Location).Quaternion();
}

void URedpointWorld::LoadFailed(const FCesium3DTilesetLoadFailureDetails& Details)
{
    if (Details.Tileset != Tileset.Get()) return;
    LoadError = true;
    // Avoid copying upstream URLs/tokens into our status files or HUD.
    UE_LOG(LogTemp, Warning, TEXT("SKYFALL tileset load failed (HTTP %d)"), Details.HttpStatusCode);
}

void URedpointWorld::WriteState(const FString& State, double Progress)
{
    Display = FString::Printf(TEXT("%s | %s | view %.0f%% | %s"), *Site, *Playback, Progress, *State);
    Display += PhysicsLabel;
    Display += WeatherLabel;
    TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
    Data->SetNumberField(TEXT("schema_version"), 1);
    Data->SetStringField(TEXT("session"), Session);
    Data->SetNumberField(TEXT("sequence"), ++Sequence);
    Data->SetStringField(TEXT("state"), State);
    if (!WeatherLabel.IsEmpty()) Data->SetStringField(TEXT("weather_visuals"), WeatherLabel);
    Data->SetNumberField(TEXT("progress"), Progress);
    FString Json;
    FJsonSerializer::Serialize(Data, TJsonWriterFactory<>::Create(&Json));
    const FString Temp = StatePath + TEXT(".tmp");
    if (FFileHelper::SaveStringToFile(Json, *Temp, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
        IFileManager::Get().Move(*StatePath, *Temp, true, true, false, true);
}

void URedpointWorld::TickComponent(float Dt, ELevelTick Tick, FActorComponentTickFunction* Function)
{
    Super::TickComponent(Dt, Tick, Function);
    if (!Enabled) return;
    ACesium3DTileset* Tiles = Cast<ACesium3DTileset>(Tileset.Get());
    ACesiumGeoreference* Geo = Cast<ACesiumGeoreference>(Georeference.Get());
    if (!Tiles || !Geo) return;
    TickWeatherEffects(Dt);
    const double Now = FPlatformTime::Seconds();
    if (Now - LastStatus >= 0.5)
    {
        LastStatus = Now;
        const double Progress = FMath::Clamp(static_cast<double>(Tiles->GetLoadProgress()), 0.0, 100.0);
        WriteState(LoadError ? TEXT("load-error") : Progress >= 100 ? TEXT("view-loaded") : TEXT("streaming"), Progress);
    }
    FVector Previous;
    for (int32 I = 0; I + 1 < PhysicsLines.Num(); I += 2)
        DrawDebugLine(GetWorld(), PhysicsLines[I], PhysicsLines[I + 1], FColor::Green, false, 0, 0, 3);
    for (int32 I = 0; I < MarkerLLH.Num(); ++I)
    {
        const FVector P = Geo->TransformLongitudeLatitudeHeightPositionToUnreal(MarkerLLH[I]);
        DrawDebugSphere(GetWorld(), P, 180, 12, FColor::Cyan, false, 0, 0, 2);
        if (I) DrawDebugLine(GetWorld(), Previous, P, FColor::Cyan, false, 0, 0, 1);
        Previous = P;
    }
}

void URedpointWorld::EndPlay(const EEndPlayReason::Type Reason)
{
    OnCesium3DTilesetLoadFailure.RemoveAll(this);
    // Components belong to the viewer only: no collision, physics or persistent actors.
    if (WeatherFog) { WeatherFog->DestroyComponent(); WeatherFog = nullptr; }
    if (RainMeshes) { RainMeshes->DestroyComponent(); RainMeshes = nullptr; }
    if (SnowMeshes) { SnowMeshes->DestroyComponent(); SnowMeshes = nullptr; }
    if (CloudMeshes) { CloudMeshes->DestroyComponent(); CloudMeshes = nullptr; }
    Super::EndPlay(Reason);
}

bool URedpointWorld::InitializeWeatherEffects(const TSharedPtr<FJsonObject>& Weather)
{
    const TSharedPtr<FJsonObject>* Visual = nullptr;
    const TSharedPtr<FJsonObject>* Source = nullptr;
    FString Kind;
    if (!Weather->TryGetObjectField(TEXT("visual"), Visual) ||
        !Weather->TryGetObjectField(TEXT("source"), Source) ||
        !(*Source)->TryGetStringField(TEXT("kind"), Kind) ||
        (Kind != TEXT("forecast-model") && Kind != TEXT("historical-reanalysis"))) return false;
    // Missing/null is unavailable, never a claim of clear weather. Reject bad numbers
    // rather than clamping malformed scene input. Limits match the frozen importer.
    const auto Read = [&](const TCHAR* Key, double Max, double& Out)
    {
        Out = -1;
        const TSharedPtr<FJsonValue>* Value = (*Visual)->Values.Find(Key);
        if (!Value || (*Value)->Type == EJson::Null) return true;
        return Kind == TEXT("forecast-model") && (*Value)->Type == EJson::Number &&
            (*Value)->TryGetNumber(Out) && RedpointWeatherMath::Valid(Out, Max);
    };
    double Rain, Snow, Visibility, Cover, Low, Mid, High, Gust, Radiation;
    if (!Read(TEXT("rain_mm"), 1000, Rain) || !Read(TEXT("snowfall_cm"), 1000, Snow) ||
        !Read(TEXT("visibility_m"), 1000000, Visibility) || !Read(TEXT("cloud_cover_pct"), 100, Cover) ||
        !Read(TEXT("cloud_low_pct"), 100, Low) || !Read(TEXT("cloud_mid_pct"), 100, Mid) ||
        !Read(TEXT("cloud_high_pct"), 100, High) || !Read(TEXT("gust_max_mps"), 150, Gust) ||
        !Read(TEXT("shortwave_w_m2"), 2000, Radiation)) return false;
    if (WindAnimation)
    {
        const TArray<TSharedPtr<FJsonValue>>* Wind = nullptr;
        if (!Weather->TryGetArrayField(TEXT("surface_wind_ned_mps"), Wind) || Wind->Num() != 3) return false;
        double Components[3];
        for (int32 I = 0; I < 3; ++I)
            if ((*Wind)[I]->Type != EJson::Number || !(*Wind)[I]->TryGetNumber(Components[I]) ||
                !FMath::IsFinite(Components[I]) || FMath::Abs(Components[I]) > 150) return false;
        WeatherWindCmS = FVector(Components[0], Components[1], 0) * 100;
        // No invented direction for a calm sample. The maximum is not a time history.
        const double Speed = WeatherWindCmS.Size();
        WeatherGustCmS = Speed > .01 && Gust >= 0 ? FMath::Max(0., Gust * 100 - Speed) : 0;
    }
    const auto ValidAccumulation = [&](const TCHAR* Key, const TCHAR* Unit, double Value)
    {
        if (Value < 0) return true;
        const TSharedPtr<FJsonObject>* Intervals = nullptr;
        const TSharedPtr<FJsonObject>* Interval = nullptr;
        FString Statistic, Units, Start, End, Sample;
        FDateTime A, B, S;
        return Weather->TryGetObjectField(TEXT("visual_intervals"), Intervals) &&
            (*Intervals)->TryGetObjectField(Key, Interval) &&
            (*Interval)->TryGetStringField(TEXT("statistic"), Statistic) && Statistic == TEXT("sum") &&
            (*Interval)->TryGetStringField(TEXT("unit"), Units) && Units == Unit &&
            (*Interval)->TryGetStringField(TEXT("start_utc"), Start) &&
            (*Interval)->TryGetStringField(TEXT("end_utc"), End) &&
            Weather->TryGetStringField(TEXT("sample_utc"), Sample) &&
            (Start.EndsWith(TEXT("Z")) || Start.EndsWith(TEXT("+00:00"))) &&
            (End.EndsWith(TEXT("Z")) || End.EndsWith(TEXT("+00:00"))) &&
            FDateTime::ParseIso8601(*Start, A) && FDateTime::ParseIso8601(*End, B) &&
            FDateTime::ParseIso8601(*Sample, S) && B == S && B - A == FTimespan::FromHours(1);
    };
    if (!ValidAccumulation(TEXT("rain_mm"), TEXT("mm"), Rain) ||
        !ValidAccumulation(TEXT("snowfall_cm"), TEXT("cm"), Snow)) return false;

    if (Visibility >= 0)
    {
        WeatherFog = NewObject<UExponentialHeightFogComponent>(GetOwner());
        WeatherFog->SetMobility(EComponentMobility::Movable);
        WeatherFog->SetWorldLocation(Position(FVector::ZeroVector));
        // Artistic, bounded mapping, NOT a meteorologically calibrated extinction.
        WeatherFog->SetFogDensity(RedpointWeatherMath::FogDensity(Visibility));
        WeatherFog->SetFogHeightFalloff(0.2f);
        WeatherFog->SetFogMaxOpacity(0.9f);
        WeatherFog->SetStartDistance(0.0f);
        WeatherFog->RegisterComponent();
    }
    const auto MakeMeshes = [&](const TCHAR* Asset) -> UInstancedStaticMeshComponent*
    {
        UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, Asset);
        if (!Mesh) return nullptr;
        auto* Component = NewObject<UInstancedStaticMeshComponent>(GetOwner());
        Component->SetMobility(EComponentMobility::Movable);
        Component->SetStaticMesh(Mesh);
        Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Component->SetGenerateOverlapEvents(false);
        Component->SetCanEverAffectNavigation(false);
        Component->SetCastShadow(false);
        Component->RegisterComponent();
        return Component;
    };
    // Intensity is a decorative count, not mm/h particle flux. Never exceeds 384
    // near-camera instances total; no spawned particle actors or allocations per tick.
    if (Rain > 0)
    {
        RainMeshes = MakeMeshes(TEXT("/Engine/BasicShapes/Cube.Cube"));
        if (!RainMeshes) return false;
        const int32 Count = RedpointWeatherMath::RainCount(Rain);
        for (int32 I = 0; I < Count; ++I) RainMeshes->AddInstance(FTransform::Identity);
        RainMeshes->SetVisibility(false);
    }
    if (Snow > 0)
    {
        SnowMeshes = MakeMeshes(TEXT("/Engine/BasicShapes/Sphere.Sphere"));
        if (!SnowMeshes) return false;
        const int32 Count = RedpointWeatherMath::SnowCount(Snow);
        for (int32 I = 0; I < Count; ++I) SnowMeshes->AddInstance(FTransform::Identity);
        SnowMeshes->SetVisibility(false);
    }
    // Cloud bases are NOT supplied by the source. Three synthetic heights relative
    // to scenario home are disclosed as approximations; total-only uses one bank.
    if (Low < 0 && Mid < 0 && High < 0) Low = Cover;
    if (Low > 0 || Mid > 0 || High > 0)
    {
        CloudMeshes = MakeMeshes(TEXT("/Engine/BasicShapes/Sphere.Sphere"));
        if (!CloudMeshes) return false;
        FRandomStream Random(19790517);
        const double Covers[] = {Low, Mid, High};
        const double Heights[] = {120000, 350000, 650000};
        for (int32 Layer = 0; Layer < 3; ++Layer)
        {
            const int32 Count = RedpointWeatherMath::CloudCount(Covers[Layer]);
            for (int32 I = 0; I < Count; ++I)
            {
                const FVector P = Position(FVector(Random.FRandRange(-400000.f, 400000.f),
                    Random.FRandRange(-400000.f, 400000.f), Heights[Layer]));
                CloudMeshes->AddInstance(FTransform(Rotation(FQuat::Identity, P), P,
                    FVector(1100, 800, Layer == 2 ? 35 : 160)), true);
            }
        }
    }
    return true;
}

void URedpointWorld::TickWeatherEffects(float Dt)
{
    if (!RainMeshes && !SnowMeshes) return;
    const APlayerController* Controller = GetWorld()->GetFirstPlayerController();
    if (!Controller || !Controller->PlayerCameraManager) return;
    const FVector Camera = Controller->PlayerCameraManager->GetCameraLocation();
    const FQuat Basis = Rotation(FQuat::Identity, Camera);
    // Decorative phase only: never changes the frozen selected time, weather, or FDM.
    if (FMath::IsFinite(Dt))
    {
        WeatherAnimationSeconds += FMath::Clamp(Dt, 0.f, .1f);
        if (!WindAnimation) WeatherAnimationSeconds = FMath::Fmod(WeatherAnimationSeconds, 120.);
    }
    const FVector Direction = WeatherWindCmS.GetSafeNormal();
    const FVector Drift = WeatherWindCmS * WeatherAnimationSeconds + Direction *
        RedpointWeatherMath::GustDistance(WeatherAnimationSeconds, WeatherGustCmS);
    const FVector WindVelocity = WeatherWindCmS + Direction *
        RedpointWeatherMath::GustSpeed(WeatherAnimationSeconds, WeatherGustCmS);
    const auto Animate = [&](UInstancedStaticMeshComponent* Meshes, bool Snow)
    {
        if (!Meshes) return;
        const int32 Count = Meshes->GetInstanceCount();
        FRandomStream Random(Snow ? 2718 : 3141);
        for (int32 I = 0; I < Count; ++I)
        {
            const float X = Random.FRandRange(-1800.f, 1800.f);
            const float Y = Random.FRandRange(-1800.f, 1800.f);
            const float SeedZ = Random.FRandRange(0.f, 2400.f);
            const float Fall = WeatherAnimationSeconds * (Snow ? 200.f : 1800.f);
            const float Z = 1200.f - FMath::Fmod(SeedZ + Fall, 2400.f);
            const double Sway = Snow ? 40.f * FMath::Sin(WeatherAnimationSeconds + I) : 0.f;
            const FVector Offset(WindAnimation ? RedpointWeatherMath::Wrap(X + Sway + Drift.X, 3600) : X + Sway,
                WindAnimation ? RedpointWeatherMath::Wrap(Y + Drift.Y, 3600) : Y, Z);
            const FQuat Tilt = WindAnimation && !Snow ? FQuat::FindBetweenNormals(FVector(0,0,-1),
                FVector(WindVelocity.X, WindVelocity.Y, -1800).GetSafeNormal()) : FQuat::Identity;
            const FVector Scale = Snow ? FVector(.04f) : FVector(.012f, .012f, .9f);
            Meshes->UpdateInstanceTransform(I, FTransform(Basis * Tilt, Camera + Basis.RotateVector(Offset), Scale),
                true, I == Count - 1, true);
        }
        Meshes->SetVisibility(true);
    };
    Animate(RainMeshes, false);
    Animate(SnowMeshes, true);
}
