// REDPOINT-owned fields inserted into the generated AOxcartPlane class.
FString RedpointSession;
FString StatusMode = TEXT("UNKNOWN"), StatusText;
int32 StatusMissionSeq = -1, StatusMissionCount = -1, StatusSeverity = 6;
int32 StatusSequence = -1;
bool StatusArmed = false, StatusGcsReady = false, bRedpointHudVisible = true;
double StatusReceivedAt = -1.e9, StatusHeartbeatAge = -1.0, StatusTextAge = -1.0;
