// Visual only. Both levels meet on the same 80 m boundary profile.
// Reuse a toroidal grid, replacing at most one section per game tick.
void AOxcartPlane::StreamLocalTerrain()
{
    if (!bSkyfallWorkspace || !Ground || bFlatLocal) return;
    TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallTerrain);
    const double BeginSlice = FPlatformTime::Seconds();
    constexpr int32 Radius = 4, Side = 2*Radius+1;
    constexpr int32 Span = 1280, Half = Span/2;
    const FVector Position = (GetActorLocation()-HomeCm)*.01;
    const int32 X0 = FMath::FloorToInt((Position.X+Half)/Span);
    const int32 Y0 = FMath::FloorToInt((Position.Y+Half)/Span);
    auto& Job = TileBuild;
    const FIntPoint Center(X0,Y0);
    if (Job.Settled && Job.Center == Center) return;
    Job.Center = Center;
    Job.Settled = false;
    if (LocalTiles.IsEmpty())
    {
        LocalTiles.SetNumZeroed(Side*Side);
        LocalKeys.Init(FIntVector(0,0,-1), Side*Side);
    }
    auto Wrap = [](int32 V) { return (V%Side+Side)%Side; };
    // A jump or return prioritizes the aircraft before filling the horizon.
    for (int32 R=0; R<=Radius; ++R)
    for (int32 Dx=-R; Dx<=R; ++Dx)
    for (int32 Dy=-R; Dy<=R; ++Dy)
    {
        if (FMath::Max(FMath::Abs(Dx),FMath::Abs(Dy)) != R) continue;
        const int32 Tx = X0+Dx, Ty = Y0+Dy;
        const int32 Slot = Wrap(Tx)*Side+Wrap(Ty);
        const int32 Step = R <= 1 ? 20 : 80;
        const FIntVector Key(Tx,Ty,Step);
        if (LocalKeys[Slot] == Key) continue;
        const float West = Tx*Span-Half, South = Ty*Span-Half;
        const int32 Cells = Span/Step;
        const int32 Width = Cells+1;
        auto& Points = Job.Points;
        auto& Normals = Job.Normals;
        auto& Colors = Job.Colors;
        auto& Indices = Job.Indices;
        if (Job.Key != Key)
        {
            if (Job.Row > 0) ++Job.Discarded;
            Job.Key = Key;
            Job.Row = 0;
            Points.Reset(Width*Width);
            Normals.Reset(Width*Width);
            Colors.Reset(Width*Width);
            if (Job.Topology != Width)
            {
                Job.Topology = 0;
                Indices.Reset(6*Cells*Cells);
            }
            if (Step == 20) Job.Heights.SetNumUninitialized((Width+2)*(Width+2));
        }
        // Cache a one-sample halo so fine-grid central differences retain
        // exactly the same 20 m stencil as the coarse boundary normals.
        const int32 Pitch = Width+2;
        const int32 End = FMath::Min(Width, Job.Row + (Step == 20 ? 12 : Width));
        if (Step == 20)
        {
            for (int32 I=Job.Row == 0 ? -1 : Job.Row+1; I<=End; ++I)
            for (int32 J=-1; J<=Width; ++J)
                Job.Heights[(I+1)*Pitch+J+1] = TerrainH(West+I*Step,South+J*Step);
        }
        ++Job.Slices;
        for (int32 I=Job.Row; I<End; ++I)
        for (int32 J=0; J<Width; ++J)
        {
            const float X=West+I*Step, Y=South+J*Step;
            const int32 Index = (I+1)*Pitch+J+1;
            float H = Step == 20 ? Job.Heights[Index] : TerrainH(X,Y);
            if (Step==20 && (I==0 || I==Cells) && J%4)
            {
                const float Base=Y-(J%4)*Step;
                H=FMath::Lerp(TerrainH(X,Base),TerrainH(X,Base+80.f),float(J%4)*.25f);
            }
            if (Step==20 && (J==0 || J==Cells) && I%4)
            {
                const float Base=X-(I%4)*Step;
                H=FMath::Lerp(TerrainH(Base,Y),TerrainH(Base+80.f,Y),float(I%4)*.25f);
            }
            const float Hx = (Step == 20 ? Job.Heights[Index+Pitch]-Job.Heights[Index-Pitch]
                                           : TerrainH(X+20.f,Y)-TerrainH(X-20.f,Y))*.025f;
            const float Hy = (Step == 20 ? Job.Heights[Index+1]-Job.Heights[Index-1]
                                           : TerrainH(X,Y+20.f)-TerrainH(X,Y-20.f))*.025f;
            const FVector Normal=FVector(-Hx,-Hy,1.).GetSafeNormal();
            const float Shade = .60f+.40f*FMath::Max(0.f,float(Normal.Z*.82+Normal.X*.45-Normal.Y*.35));
            Points.Add(FVector(I*Step,J*Step,H)*100.);
            Normals.Add(Normal);
            Colors.Add((TerrainColor(X,Y,H,FMath::Sqrt(Hx*Hx+Hy*Hy))*Shade).ToFColor(true));
            if (Job.Topology!=Width && I<Cells && J<Cells)
            {
                const int32 B=I*Width+J;
                Indices.Append({B,B+1,B+Width+1,B,B+Width+1,B+Width});
            }
        }
        Job.Row = End;
        const double Submit = FPlatformTime::Seconds();
        Job.WorstSlice = FMath::Max(Job.WorstSlice, Submit - BeginSlice);
        if (End < Width) return;
        Job.Topology = Width;
        TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallSubmitTile);
        if (!LocalTiles[Slot])
        {
            auto* NewTile=NewObject<UProceduralMeshComponent>(this);
            NewTile->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            NewTile->SetCastShadow(false);
            NewTile->SetUsingAbsoluteLocation(true);
            NewTile->SetUsingAbsoluteRotation(true);
            NewTile->RegisterComponent();
            NewTile->SetMaterial(0,Ground->GetMaterial(1));
            LocalTiles[Slot]=NewTile;
        }
        auto* Tile=LocalTiles[Slot].Get();
        Tile->SetWorldLocation(HomeCm + FVector(West*100.,South*100.,.3));
        // Scrolling the far ring preserves its topology.
        // Update the existing section without recreating the scene proxy.
        if (LocalKeys[Slot].Z == Step)
        {
            Tile->UpdateMeshSection(0,Points,Normals,TArray<FVector2D>(),Colors,TArray<FProcMeshTangent>());
            ++Job.Reused;
        }
        else
        {
            Tile->CreateMeshSection(0,Points,Indices,Normals,TArray<FVector2D>(),Colors,TArray<FProcMeshTangent>(),false);
        }
        LocalKeys[Slot]=Key;
        ++Job.Published;
        Job.WorstSubmit = FMath::Max(Job.WorstSubmit,FPlatformTime::Seconds()-Submit);
        Job.Row = 0;
        Job.Key = FIntVector(0,0,-1);
        return;
    }
    if (Job.FirstGridFrame < 0) Job.FirstGridFrame = RedpointMetricsCount;
    Job.Settled = true;
}
