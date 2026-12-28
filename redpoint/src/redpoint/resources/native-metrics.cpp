void AOxcartPlane::FlushRedpointMetrics()
{
    if (RedpointMetricsPath.IsEmpty() || RedpointMetricsBuffer.IsEmpty()) return;
    if (!FFileHelper::SaveStringToFile(RedpointMetricsBuffer, *RedpointMetricsPath,
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_Append))
    {
        UE_LOG(LogTemp, Error, TEXT("REDPOINT: frame metrics write failed"));
        RedpointMetricsPath.Empty();
    }
    RedpointMetricsBuffer.Empty();
}

void AOxcartPlane::RecordRedpointFrame(float Dt)
{
    PublishRedpointWindow();
    if (RedpointMetricsPath.IsEmpty() || RedpointMetricsCount >= 2000000) return;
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
        UE_LOG(LogTemp, Error, TEXT("REDPOINT: owned window receipt could not be created"));
        RedpointWindowReceiptPath.Empty();
        return;
    }
    bRedpointWindowReported = true;
}
