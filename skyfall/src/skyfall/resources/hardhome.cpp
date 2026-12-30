// FW05 is scenery. Never adjust incoming poses or send forces to the simulator.
bool AOxcartPlane::ShowHardhome()
{
    if (Launcher->GetNumSections() == 2)
    {
        Launcher->SetVisibility(true);
        return true;
    }
    const FString Asset = FPaths::ProjectDir() / TEXT("SkyfallFW05.stl");
    const int64 Size = IFileManager::Get().FileSize(*Asset);
    if (Size < 134 || Size > 50000084) return false;
    TArray<uint8> Data;
    if (!FFileHelper::LoadFileToArray(Data, *Asset) || Data.Num() != Size) return false;
    static constexpr char Signature[] = "SKYFALL FW05 A ground v1";
    if (FMemory::Memcmp(Data.GetData(), Signature, sizeof(Signature)) != 0) return false;
    uint32 Count = 0;
    FMemory::Memcpy(&Count, Data.GetData()+80, 4);
    if (84 + int64(Count)*50 != Size) return false;

    // HARDHOME +X toward the exit, +Y port, +Z up. Unreal +Y north, +X east.
    // Origin is below the reference aircraft, independent of the aircraft actor.
    TArray<FVector> Points[2], Normals[2];
    TArray<int32> Indices[2];
    for (uint32 I = 0; I < Count; ++I)
    {
        const uint8* Record = Data.GetData()+84+50*I;
        float Values[12];
        uint16 Section = 0;
        FMemory::Memcpy(Values, Record, sizeof(Values));
        FMemory::Memcpy(&Section, Record+48, 2);
        if (Section > 1) return false;
        for (float Value : Values)
            if (!FMath::IsFinite(Value) || FMath::Abs(Value) > 3100.f) return false;
        const FVector Normal(-Values[1], Values[0], Values[2]);
        // UE's front-face convention is opposite to the STEP tessellation.
        for (int32 K = 3; K > 0; --K)
        {
            const float* P = Values + 3*K;
            Indices[Section].Add(Points[Section].Num());
            Points[Section].Emplace(-P[1]*.1, (P[0]-228.71)*.1, P[2]*.1);
            Normals[Section].Add(Normal.GetSafeNormal());
        }
    }
    if (Points[0].IsEmpty() || Points[1].IsEmpty()) return false;
    UMaterialInterface* Base = LoadObject<UMaterialInterface>(nullptr,
        TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
    for (int32 I = 0; I < 2; ++I)
    {
        Launcher->CreateMeshSection(I, Points[I], Indices[I], Normals[I],
            TArray<FVector2D>(), TArray<FColor>(), TArray<FProcMeshTangent>(), false);
        if (Base)
        {
            UMaterialInstanceDynamic* Mat = UMaterialInstanceDynamic::Create(Base, this);
            Mat->SetVectorParameterValue(TEXT("Color"), I == 0 ?
                FLinearColor(.055f, .115f, .22f) : FLinearColor(.74f, .78f, .82f));
            Launcher->SetMaterial(I, Mat);
        }
    }
    Launcher->SetWorldLocationAndRotation(HomeCm + FVector(0.,0.,.35), FRotator::ZeroRotator);
    Launcher->SetVisibility(true);
    UE_LOG(LogTemp, Display, TEXT("SKYFALL: HARDHOME FW05 A ground frame, %u triangles"), Count);
    return true;
}
