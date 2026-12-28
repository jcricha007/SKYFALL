// Structured display context only. Legacy demo-caption strings are rejected.
void AOxcartPlane::ReceiveCaptions()
{
    if (!CapSock || RedpointSession.Len() != 32) return;
    uint32 Size = 0;
    // Bound both allocation and per-frame work, including malformed traffic.
    for (int32 N = 0; N < 32 && CapSock->HasPendingData(Size); ++N)
    {
        TArray<uint8> Bytes;
        Bytes.SetNumUninitialized(FMath::Min<uint32>(Size, 4096u) + 1);
        int32 Read = 0;
        if (!CapSock->Recv(Bytes.GetData(), Bytes.Num() - 1, Read) || Read <= 0 || Size > 4096u) continue;
        const FUTF8ToTCHAR Utf8(reinterpret_cast<const ANSICHAR*>(Bytes.GetData()), Read);
        const FString Wire(Utf8.Length(), Utf8.Get());
        TSharedPtr<FJsonObject> Obj;
        const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Wire);
        if (!FJsonSerializer::Deserialize(Reader, Obj) || !Obj.IsValid()) continue;
        FString Kind, Session, Mode, Message;
        double Version = 0, Sequence = -1, HeartbeatAge = -1, TextAge = -1;
        double MissionSeq = -1, MissionCount = -1, Severity = -1;
        bool Armed = false, GcsReady = false;
        if (!Obj->TryGetStringField(TEXT("kind"), Kind) || Kind != TEXT("redpoint-viewer-status") ||
            !Obj->TryGetNumberField(TEXT("schema_version"), Version) || Version != 1.0 ||
            !Obj->TryGetStringField(TEXT("session"), Session) || Session != RedpointSession ||
            !Obj->TryGetNumberField(TEXT("sequence"), Sequence) ||
            !Obj->TryGetStringField(TEXT("mode"), Mode) || Mode.IsEmpty() || Mode.Len() > 32 ||
            !Obj->TryGetBoolField(TEXT("armed"), Armed) ||
            !Obj->TryGetBoolField(TEXT("gcs_ready"), GcsReady) ||
            !Obj->TryGetNumberField(TEXT("heartbeat_age_s"), HeartbeatAge) ||
            !Obj->TryGetNumberField(TEXT("mission_seq"), MissionSeq) ||
            !Obj->TryGetNumberField(TEXT("mission_count"), MissionCount) ||
            !Obj->TryGetStringField(TEXT("text"), Message) || Message.Len() > 200 ||
            !Obj->TryGetNumberField(TEXT("severity"), Severity) ||
            !Obj->TryGetNumberField(TEXT("text_age_s"), TextAge)) continue;
        const auto IntegerInRange = [](double V, int32 Low, int32 High)
        {
            return FMath::IsFinite(V) && V >= Low && V <= High && double(int32(V)) == V;
        };
        const auto AgeValid = [](double V) { return FMath::IsFinite(V) && (V == -1.0 || (V >= 0.0 && V <= 1.e6)); };
        if (!IntegerInRange(Sequence, 1, MAX_int32) || Sequence <= StatusSequence ||
            !IntegerInRange(MissionSeq, -1, 65535) || !IntegerInRange(MissionCount, -1, 65535) ||
            !IntegerInRange(Severity, 0, 7) || !AgeValid(HeartbeatAge) || !AgeValid(TextAge)) continue;
        // Apply the complete packet atomically, after all validation succeeds.
        StatusMode = Mode; StatusText = Message; StatusArmed = Armed; StatusGcsReady = GcsReady;
        StatusMissionSeq = int32(MissionSeq); StatusMissionCount = int32(MissionCount);
        StatusSeverity = int32(Severity); StatusSequence = int32(Sequence);
        StatusHeartbeatAge = HeartbeatAge; StatusTextAge = TextAge;
        StatusReceivedAt = FPlatformTime::Seconds();
    }
}
