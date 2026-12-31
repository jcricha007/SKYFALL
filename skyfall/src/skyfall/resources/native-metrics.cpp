void AOxcartPlane::FlushRedpointMetrics()
{
    TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallWriteFrames);
    FlushSampleClock();
    if (RedpointMetricsPath.IsEmpty() || RedpointMetricsBuffer.IsEmpty()) return;
    if (!FFileHelper::SaveStringToFile(RedpointMetricsBuffer, *RedpointMetricsPath,
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_Append))
    {
        UE_LOG(LogTemp, Error, TEXT("SKYFALL: frame metrics write failed"));
        RedpointMetricsPath.Empty();
    }
    RedpointMetricsBuffer.Empty();
}

void AOxcartPlane::FinishSkyfallMetrics()
{
    FlushRedpointMetrics();
    if (!bSkyfallStopRequested || RedpointMetricsPath.IsEmpty()) return;
    if (bSkyfallWorkspace)
    {
        const FString TerrainStats = FString::Printf(
            TEXT("{\"pid\":%u,\"flat\":%s,\"published\":%d,\"slices\":%d,\"discarded\":%d,")
            TEXT("\"reused\":%d,\"first_grid_frame\":%d,")
            TEXT("\"max_slice_ms\":%.6f,\"max_submit_ms\":%.6f,\"max_poll_ms\":%.6f,\"reply_retries\":%d}"),
            FPlatformProcess::GetCurrentProcessId(), bFlatLocal ? TEXT("true") : TEXT("false"),
            TileBuild.Published, TileBuild.Slices, TileBuild.Discarded, TileBuild.Reused, TileBuild.FirstGridFrame,
            TileBuild.WorstSlice*1000.,
            TileBuild.WorstSubmit*1000., WorkspaceMaxPollGap*1000., WorkspaceWriteRetries);
        FFileHelper::SaveStringToFile(TerrainStats, *(RedpointMetricsPath + TEXT(".terrain")),
            FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_NoReplaceExisting);
        UE_LOG(LogTemp, Display, TEXT("SKYFALL: closing generation %d, frames %d, polls %d, longest gap %.2f ms, write retries %d"),
            WorkspaceGeneration, RedpointMetricsCount, WorkspacePolls, WorkspaceMaxPollGap * 1000., WorkspaceWriteRetries);
    }
    const FString Receipt = FString::Printf(TEXT("{\"pid\":%u,\"frames\":%d}"),
        FPlatformProcess::GetCurrentProcessId(), RedpointMetricsCount);
    if (!FFileHelper::SaveStringToFile(Receipt, *(RedpointMetricsPath + TEXT(".closed")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_NoReplaceExisting))
    {
        UE_LOG(LogTemp, Error, TEXT("SKYFALL: could not record viewer shutdown"));
    }
}

void AOxcartPlane::RecordRedpointFrame(float Dt)
{
    PublishRedpointWindow();
    // The supervisor owns a fresh metrics path for each viewer. Never accept
    // exit commands over the pose or status sockets.
    const double Now = FPlatformTime::Seconds();
    if (!RedpointMetricsPath.IsEmpty() && !bSkyfallStopRequested && Now >= SkyfallNextStopCheck)
    {
        SkyfallNextStopCheck = Now + 0.1;
        if (FPaths::FileExists(RedpointMetricsPath + TEXT(".stop")))
        {
            bSkyfallStopRequested = true;
            FPlatformMisc::RequestExit(false);
        }
    }
    if (RedpointMetricsPath.IsEmpty()) return;
    if (RedpointMetricsCount == 1800000)
    {
        FFileHelper::SaveStringToFile(TEXT("Restart before the next flight"),
            *(RedpointMetricsPath + TEXT(".capacity")));
    }
    if (RedpointMetricsCount >= 2000000)
    {
        // Exit instead of claiming a terminal receipt for an unrecorded tick.
        UE_LOG(LogTemp, Error, TEXT("SKYFALL: frame capacity reached. Restart the viewer."));
        FlushRedpointMetrics();
        RedpointMetricsPath.Reset();
        FPlatformMisc::RequestExit(false);
        return;
    }
    int32 Width = 0, Height = 0;
    if (APlayerController* PC = UGameplayStatics::GetPlayerController(this, 0)) PC->GetViewportSize(Width, Height);
    const double Age = bEverLive ? FMath::Max(0., double(GetWorld()->GetTimeSeconds()) - LastPacketTime) : -1.;
    const double Lag = Buffer.Num() && RedpointRenderedTime >= 0 ? FMath::Max(0., Buffer.Last().T - RedpointRenderedTime) : -1.;
    RedpointMetricsBuffer += FString::Printf(TEXT("%d,%.9f,%.9f,%.9f,%.9f,%d,%d,%d\n"),
        RedpointMetricsCount++, double(Dt), Age, Lag, RedpointRenderedTime, CamMode, Width, Height);
    if (RedpointMetricsCount % 120 == 0) FlushRedpointMetrics();
}

void AOxcartPlane::PublishRedpointWindow()
{
    if (bRedpointWindowReported || RedpointWindowReceiptPath.IsEmpty()) return;
    UGameViewportClient* Viewport = GetWorld() ? GetWorld()->GetGameViewport() : nullptr;
    if (!Viewport) return;
    const TSharedPtr<SWindow> Window = Viewport->GetWindow();
    if (!Window.IsValid() || !Window->GetNativeWindow().IsValid()) return;
    const void* Handle = Window->GetNativeWindow()->GetOSWindowHandle();
    if (!Handle) return;
    const FString Json = FString::Printf(TEXT("{\"schema_version\":1,\"kind\":\"redpoint-viewer-window\",\"pid\":%u,\"handle\":\"%llu\"}"),
        FPlatformProcess::GetCurrentProcessId(), static_cast<unsigned long long>(reinterpret_cast<UPTRINT>(Handle)));
    if (!FFileHelper::SaveStringToFile(Json, *RedpointWindowReceiptPath,
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_NoReplaceExisting))
    {
        UE_LOG(LogTemp, Error, TEXT("SKYFALL: owned window receipt could not be created"));
        RedpointWindowReceiptPath.Empty();
        return;
    }
    bRedpointWindowReported = true;
}
