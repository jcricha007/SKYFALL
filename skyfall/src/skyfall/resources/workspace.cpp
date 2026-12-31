// Session-local mailbox. Geometry is always our sibling file, never a path in a message.
// A reader can hold the old reply open on Windows. Retain one response
// until it is published or a newer generation supersedes it.
void AOxcartPlane::PublishWorkspaceReply()
{
    if (PendingWorkspaceReply.IsEmpty()) return;
    if (FFileHelper::SaveStringToFile(PendingWorkspaceReply, *(RedpointMetricsPath + TEXT(".loaded")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
    {
        PendingWorkspaceReply.Reset();
        return;
    }
    ++WorkspaceWriteRetries;
    if (WorkspaceWriteRetries == 1)
        UE_LOG(LogTemp, Warning, TEXT("SKYFALL: retrying mesh receipt %d"), WorkspaceGeneration);
}

void AOxcartPlane::PollWorkspace()
{
    if (!bSkyfallWorkspace || RedpointMetricsPath.IsEmpty()) return;
    const double Now = FPlatformTime::Seconds();
    // Geometry can be consumed before a long first draw or shader stall.
    // Signal the active generation separately from the writer-owned metrics CSV.
    if (WorkspaceGeneration > 0 && WorkspaceWarmFrames >= 0)
    {
        // The aircraft receipt may arrive while the initial grid is still
        // being generated. Keep those frames in the startup trace, before Fly.
        const bool bSceneReady = bFlatLocal || TileBuild.Settled;
        WorkspaceWarmFrames = (bSceneReady && Now - WorkspaceLastTick <= .1) ? WorkspaceWarmFrames + 1 : 0;
        if (WorkspaceWarmFrames >= 24)
        {
            const FString Ready = FString::FromInt(WorkspaceGeneration);
            if (FFileHelper::SaveStringToFile(Ready, *(RedpointMetricsPath + TEXT(".drawn")),
                    FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
                WorkspaceWarmFrames = -1;
        }
    }
    WorkspaceLastTick = Now;
    if (Now < WorkspaceNextCheck) return;
    WorkspaceNextCheck = Now + 0.10;
    TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallMailbox);
    ++WorkspacePolls;
    if (WorkspacePollTime > 0.) WorkspaceMaxPollGap = FMath::Max(WorkspaceMaxPollGap, Now - WorkspacePollTime);
    WorkspacePollTime = Now;
    PublishWorkspaceReply();
    const FString Request = RedpointMetricsPath + TEXT(".load");
    if (!FPaths::FileExists(Request)) return;
    FString Json;
    if (IFileManager::Get().FileSize(*Request) > 1024 ||
        !FFileHelper::LoadFileToString(Json, *Request)) return;
    TSharedPtr<FJsonObject> Data;
    const auto Reader = TJsonReaderFactory<>::Create(Json);
    int32 Id = 0;
    if (!FJsonSerializer::Deserialize(Reader, Data) || !Data.IsValid() ||
        !Data->TryGetNumberField(TEXT("id"), Id) || Id <= WorkspaceGeneration) return;
    TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallLoadAircraft);
    UE_LOG(LogTemp, Display, TEXT("SKYFALL: mesh request %d at frame %d, polls %d, longest gap %.2f ms"),
        Id, RedpointMetricsCount, WorkspacePolls, WorkspaceMaxPollGap * 1000.);
    WorkspaceGeneration = Id;
    WorkspaceWarmFrames = 0;
    PauseEdge = 0;
    bRebaseNextPose = false;
    WorkspaceEnd = 0;
    WorkspaceFirstFrame = -1;
    Buffer.Reset();
    ClockOffset = 1.e9;
    LastPacketTime = -100.;
    RedpointRenderedTime = -1.;
    bLive = bEverLive = false;
    ClearSkyfallParts();
    bSkyfallRig = bSkyfallFree = bSkyfallGearDown = false;
    SkyfallGear = 0.;
    Data->TryGetBoolField(TEXT("articulated"), bSkyfallRig);
    Body->ClearAllMeshSections();
    Launcher->SetVisibility(false);
    bool FrameVisible = false, VulcanFit = false;
    bool Show = false, Rotary = false;
    double X = 0., Y = 0., Z = 0.;
    bool Ok = Data->TryGetBoolField(TEXT("show"), Show);
    if (Show)
    {
        StlPath = RedpointMetricsPath + FString::Printf(TEXT(".%d.stl"), Id);
        Ok = Data->TryGetNumberField(TEXT("x"), X) && Data->TryGetNumberField(TEXT("y"), Y)
            && Data->TryGetNumberField(TEXT("z"), Z) && Data->TryGetBoolField(TEXT("rotary"), Rotary)
            && FMath::IsFinite(X) && FMath::IsFinite(Y) && FMath::IsFinite(Z);
        CgStlMm = FVector(X, Y, Z);
        const int64 Size = IFileManager::Get().FileSize(*StlPath);
        Ok = Ok && Size >= 134 && Size <= 50000084 && BuildMeshFromStl();
        FrameVisible = Ok && !Rotary && ShowHardhome();
        Data->TryGetBoolField(TEXT("vulcan_fit"), VulcanFit);
    }
    const FBox Bounds = Body->Bounds.GetBox();
    WorkspaceDistance = Ok && Show ? FMath::Clamp(Bounds.GetExtent().Size() * 2.5, 60., 30000.) : 300.;
    if (Ok && Show) WorkspaceDistance = FMath::Max(WorkspaceDistance, ChaseClearance*1.4);
    const double Height = Ok && Show ? FMath::Max(5., GetActorLocation().Z - Bounds.Min.Z + 5.) : 20.;
    // The dry-fit reference is only valid for the pinned Vulcan exterior and CG.
    // Other fixed wings float clear of the rails pending a matching fit reference.
    const bool Fit = FrameVisible && VulcanFit;
    const double PreviewZ = Fit ? 38.06 : Height + (FrameVisible ? 61. : (Rotary ? 0. : RampBaseHeightCm));
    SetActorLocation(HomeCm + FVector(0., 0., PreviewZ));
    Rot = FRotator(Fit ? 7.37938 : 0., 90., 0.).Quaternion();
    CamPos = FVector::ZeroVector;
    FwdSmooth = Rot.GetForwardVector();
    PendingWorkspaceReply = FString::Printf(TEXT("%d %d"), Id, int32(Ok));
    PublishWorkspaceReply();
}

// Mark idle only after recording the actual final interpolated sample. Never
// infer completion from silence, which would mask a lost or stalled sender.
void AOxcartPlane::FinishWorkspaceFlight()
{
    if (!bSkyfallWorkspace || RedpointMetricsPath.IsEmpty() || RedpointRenderedTime < 0) return;
    if (WorkspaceFirstFrame < 0) WorkspaceFirstFrame = RedpointMetricsCount - 1;
    if (!WorkspaceEnd || RedpointRenderedTime != double(WorkspaceTarget)) return;
    FlushRedpointMetrics();
    if (RedpointMetricsPath.IsEmpty()) return;
    const FString Result = FString::Printf(TEXT("%d %u %d %d"), WorkspaceGeneration,
        WorkspaceEnd, WorkspaceFirstFrame, RedpointMetricsCount);
    if (!FFileHelper::SaveStringToFile(Result, *(RedpointMetricsPath + TEXT(".finished")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM)) return;
    WorkspaceFirstFrame = -1;
    RotorFrames.Reset();
    CompletedFlight = WorkspaceEnd;
    PauseEdge = 0;
    bRebaseNextPose = false;
    WorkspaceEnd = 0;
    Buffer.Reset();
    ClockOffset = 1.e9;
    LastPacketTime = -100.;
    RedpointRenderedTime = -1.;
}

// Only an explicit, ordered edge for this flight can freeze or rebase time.
// Unknown silence stays visible in the unmodified frame log.
void AOxcartPlane::MarkPause(const uint8* Data)
{
    int32 Gen;
    uint32 Flight, Edge;
    float Last;
    FMemory::Memcpy(&Gen, Data+4, 4);
    FMemory::Memcpy(&Flight, Data+8, 4);
    FMemory::Memcpy(&Edge, Data+12, 4);
    FMemory::Memcpy(&Last, Data+16, 4);
    if (Gen != WorkspaceGeneration || Flight != CompletedFlight + 1 || WorkspaceEnd ||
        Edge != PauseEdge + 1 || !Buffer.Num() || double(Last) != Buffer.Last().T ||
        RedpointMetricsPath.IsEmpty() || RedpointMetricsCount >= 2000000) return;
    const FString Row = FString::Printf(TEXT("%d %u %u %d %.9f\n"), Gen, Flight, Edge,
        RedpointMetricsCount, double(Last));
    if (!FFileHelper::SaveStringToFile(Row, *(RedpointMetricsPath + TEXT(".pauses")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_Append)) return;
    PauseEdge = Edge;
    bRebaseNextPose = !(Edge & 1);
}

void AOxcartPlane::FlushSampleClock()
{
    if (SampleClock.IsEmpty()) return;
    if (!RedpointMetricsPath.IsEmpty() && !FFileHelper::SaveStringToFile(SampleClock,
        *(RedpointMetricsPath + TEXT(".samples")), FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM,
        &IFileManager::Get(), FILEWRITE_Append))
        UE_LOG(LogTemp, Error, TEXT("SKYFALL: control sample timing write failed"));
    SampleClock.Reset();
}
