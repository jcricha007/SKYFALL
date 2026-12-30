// Optional CAD part data. Split once at import. The body still owns the
// remaining facets and the original mesh normals are reused on both sides.
void AOxcartPlane::ClearSkyfallParts()
{
    for (auto& Part : SkyfallParts) if (Part) Part->DestroyComponent();
    SkyfallParts.Reset();
    SkyfallAxes.Reset();
    SkyfallChannels.Reset();
    SkyfallScales.Reset();
    RotorFrames.Reset();
}

bool AOxcartPlane::PartitionSkyfallMesh(TArray<FVector>& V, TArray<FVector>& N, TArray<int32>& T)
{
    if (!bSkyfallWorkspace || !bSkyfallRig) return true;
    FString Json;
    const FString Path = StlPath + TEXT(".parts");
    if (IFileManager::Get().FileSize(*Path) > 16384 || !FFileHelper::LoadFileToString(Json,*Path)) return false;
    TArray<TSharedPtr<FJsonValue>> Rows;
    const auto Reader = TJsonReaderFactory<>::Create(Json);
    if (!FJsonSerializer::Deserialize(Reader, Rows) || Rows.IsEmpty() || Rows.Num()>16) return false;
    int32 Prev = 0;
    TArray<int32> Remaining;
    for (const auto& Value : Rows)
    {
        const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
        if (!Value->TryGetArray(Row) || Row->Num()!=13) return false;
        double X[13];
        for (int32 I=0; I<13; ++I)
        {
            if (!(*Row)[I]->TryGetNumber(X[I]) || !FMath::IsFinite(X[I]) || FMath::Abs(X[I])>1000000.) return false;
        }
        const int32 Start=int32(X[0])*3, End=int32(X[1])*3, Channel=int32(X[2]);
        if (Start<Prev || End<=Start || End>V.Num() || Channel<0 || Channel>6) return false;
        for (int32 I=Prev; I<Start; ++I) Remaining.Add(I);
        Prev = End;
        const FVector Center(X[3], X[4], X[5]);
        const FVector Axis(X[6],X[7],X[8]);
        if (!Axis.IsUnit()) return false;
        TArray<FVector> Vertices, Normals;
        TArray<int32> Indices;
        for (int32 I=Start; I<End; ++I)
        {
            Vertices.Add(V[I]-Center);
            Normals.Add(N[I]);
            Indices.Add(I-Start);
        }
        UProceduralMeshComponent* Part = NewObject<UProceduralMeshComponent>(this);
        Part->SetupAttachment(Pivot);
        Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Part->RegisterComponent();
        Part->SetRelativeLocation(Center*ScaleF);
        Part->SetRelativeScale3D(FVector(ScaleF));
        Part->CreateMeshSection(0, Vertices, Indices, Normals, TArray<FVector2D>(), TArray<FColor>(),
                                TArray<FProcMeshTangent>(), false);
        if (UMaterialInterface* M = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial")))
        {
            UMaterialInstanceDynamic* Mat = UMaterialInstanceDynamic::Create(M,this);
            Mat->SetVectorParameterValue(TEXT("Color"), FLinearColor(float(X[10]),float(X[11]),float(X[12])));
            Part->SetMaterial(0, Mat);
        }
        SkyfallParts.Add(Part);
        SkyfallAxes.Add(Axis.GetSafeNormal());
        SkyfallChannels.Add(Channel);
        SkyfallScales.Add(X[9]);
    }
    for (int32 I=Prev; I<T.Num(); ++I) Remaining.Add(I);
    T=MoveTemp(Remaining);
    UE_LOG(LogTemp, Display, TEXT("SKYFALL loaded %d articulated parts"), SkyfallParts.Num());
    return true;
}

void AOxcartPlane::AnimateSkyfallParts()
{
    if (!bSkyfallWorkspace || SkyfallParts.IsEmpty() || RedpointRenderedTime<0.) return;
    const double T=RedpointRenderedTime;
    while (RotorFrames.Num()>1 && RotorFrames[1].X<=T) RotorFrames.RemoveAt(0);
    FVector Phase=RotorFrames.IsEmpty()?FVector::ZeroVector:RotorFrames[0];
    if (RotorFrames.Num()>1 && RotorFrames[1].X>Phase.X)
        Phase=FMath::Lerp(Phase,RotorFrames[1],FMath::Clamp((T-Phase.X)/(RotorFrames[1].X-Phase.X),0.,1.));
    for (int32 I=0; I<SkyfallParts.Num(); ++I)
    {
        const int32 Ch=SkyfallChannels[I];
        const double Value=Ch==1?Phase.Y:Ch==2?Phase.Z:Ch==6?SkyfallGear:
            (Ch>=3 && Ch<=5)?FMath::Clamp(double(Pkt[Ch+5]),-1.,1.):0.;
        SkyfallParts[I]->SetRelativeRotation(FQuat(SkyfallAxes[I],FMath::DegreesToRadians(Value*SkyfallScales[I])));
    }
}
