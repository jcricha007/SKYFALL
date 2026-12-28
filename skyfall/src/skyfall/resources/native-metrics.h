// CPU tick observations, not GPU-present timestamps. No physics authority.
FString RedpointMetricsPath, RedpointMetricsBuffer;
int32 RedpointMetricsCount = 0;
double RedpointRenderedTime = -1;
void RecordRedpointFrame(float Dt);
void FlushRedpointMetrics();
FString RedpointWindowReceiptPath;
bool bRedpointWindowReported = false;
void PublishRedpointWindow();
