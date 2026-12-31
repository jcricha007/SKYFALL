"""Apply small, checked SKYFALL adaptations to a copied reference viewer.

The OXCART snapshot stays byte-for-byte intact. Retain its mesh, terrain, pose
interpolation and cameras; disable its demo/control side channels in the copy.
"""
import json
from pathlib import Path
import re

from .scenario import PACKAGE, VENDOR
from .snapshot import verify_snapshot


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Pinned viewer adapter anchor changed; inspect before updating the snapshot")
    return text.replace(old, new, 1)


def adapt_ue59_copy(project):
    """Update the prepared copy only. UE 5.9 checks FString format types at compile time."""
    descriptor = project / "UEReferenceApp.uproject"
    data = json.loads(descriptor.read_bytes())
    data["EngineAssociation"] = "5.9"
    descriptor.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    # Match the per-monitor DPI awareness of the Windows workbench for docking.
    config = project / "Config/DefaultEngine.ini"
    config.parent.mkdir(exist_ok=True)
    lines = config.read_text(encoding="utf-8").splitlines() if config.exists() else []
    section = "[/Script/Engine.UserInterfaceSettings]"
    setting = "bAllowHighDPIInGameMode"
    inside = False
    found = False
    updated = []
    for line in lines:
        if line.lstrip().startswith("["):
            inside = line.strip().casefold() == section.casefold()
            if inside and not found:
                updated.extend([line, setting + "=True"])
                found = True
                continue
        if not (inside and line.partition("=")[0].strip().casefold() == setting.casefold()):
            updated.append(line)
    if not found:
        updated.extend(["", section, setting + "=True"])
    config.write_text("\n".join(updated) + "\n", encoding="utf-8")
    header = project / ("Plugins/JSBSimFlightDynamicsModel/Source/"
                        "JSBSimFlightDynamicsModel/Public/FDMTypes.h")
    if header.is_file():
        raw = header.read_bytes()
        old = b'ProbabilityOfExceedence %.2f"), TurbType, TurbGain, TurbRate,'
        if raw.count(old) == 1:
            header.write_bytes(raw.replace(old, old.replace(b', TurbType,', b', static_cast<int32>(TurbType),')))


def install_overlay(project):
    verify_snapshot()
    project = Path(project)
    module = project / "Source/UEReferenceApp"
    for path in (VENDOR / "unreal/Source").iterdir():
        text = path.read_text(encoding="utf-8")
        if path.name == "OxcartPlane.h":
            text = replace_once(text, "struct FSample { double T;", "struct FSample { FVector Controls; double T, Received;")
            text = replace_once(text, "TObjectPtr<UStaticMeshComponent> Ramp;",
                                "TObjectPtr<UProceduralMeshComponent> Launcher;")
            text = replace_once(text, "\t// ---- read by the HUD", """    void PollWorkspace();
    void PublishWorkspaceReply();
    FString PendingWorkspaceReply;
    double WorkspaceMaxPollGap = 0., WorkspacePollTime = 0.;
    int32 WorkspacePolls = 0, WorkspaceWriteRetries = 0;
    bool bFlatLocal = false;
    void StreamLocalTerrain();
    UPROPERTY() TArray<TObjectPtr<UProceduralMeshComponent>> LocalTiles;
    TArray<FIntVector> LocalKeys;
    // Only complete sections reach the render thread. Drop unfinished work
    // on a camera teleport or a level-of-detail change.
    struct FTileBuild
    {
        FIntVector Key = FIntVector(0,0,-1);
        FIntPoint Center = FIntPoint(0,0);
        bool Settled = false;
        int32 Row = 0, Published = 0, Slices = 0, Discarded = 0;
        int32 Topology = 0, Reused = 0, FirstGridFrame = -1;
        TArray<FVector> Points, Normals;
        TArray<FColor> Colors;
        TArray<int32> Indices;
        TArray<float> Heights;
        double WorstSlice = 0., WorstSubmit = 0.;
    };
    FTileBuild TileBuild;
    FVector FpvAnchor = FVector(34.,0.,9.);
    FVector RenderedControls = FVector::ZeroVector;
    double ChaseClearance = 40.;
    bool bProfileOrbit = false;
    TArray<uint8> PoseDatagram;
    // Actor-local storage is invalidated when this viewer build exits.
    struct FDecodedPlane
    {
        FVector Cg;
        float Scale = 0.f;
        FString Rig;
        TArray<uint8> Bytes;
        TArray<FVector> Points, Normals;
        TArray<int32> Faces;
        int64 Cost() const
        {
            return Bytes.GetAllocatedSize() + Points.GetAllocatedSize() + Normals.GetAllocatedSize()
                + Faces.GetAllocatedSize() + Rig.GetAllocatedSize();
        }
    };
    TArray<FDecodedPlane> PlaneCache;
    FString RigSource;
    bool ShowHardhome();
    bool bSkyfallWorkspace = false;
    double WorkspaceNextCheck = 0., WorkspaceDistance = 300.;
    int32 WorkspaceGeneration = 0, WorkspaceFirstFrame = -1;
    uint32 WorkspaceEnd = 0, CompletedFlight = 0, PauseEdge = 0;
    bool bRebaseNextPose = false;
    FString SampleClock;
    void MarkPause(const uint8* Data);
    void FlushSampleClock();
    int32 WorkspaceWarmFrames = 0;
    double WorkspaceLastTick = 0.;
    float WorkspaceTarget = -1.f;
    void FinishWorkspaceFlight();
    void ClearSkyfallParts();
    void AnimateSkyfallParts();
    bool PartitionSkyfallMesh(TArray<FVector>& V, TArray<FVector>& N, TArray<int32>& T);
    bool bSkyfallRig = false, bSkyfallFree = false, bSkyfallGearDown = false;
    double SkyfallGear = 0.;
    UPROPERTY() TArray<TObjectPtr<UProceduralMeshComponent>> SkyfallParts;
    TArray<FVector> SkyfallAxes, RotorFrames;
    TArray<int32> SkyfallChannels;
    TArray<double> SkyfallScales;
\t// ---- read by the HUD""")
            text = replace_once(text, "\t// ---- read by the HUD", (PACKAGE / "resources/native-metrics.h").read_text(encoding="utf-8") + "\n\t// ---- read by the HUD")
            text = replace_once(text, "bool bAcrobatics = true;", "bool bAcrobatics = false;")
            text = replace_once(text, "\t// ---- read by the HUD", (PACKAGE / "resources/native-status.h").read_text(encoding="utf-8") + "\n\t// ---- read by the HUD")
        elif path.name == "OxcartPlane.cpp":
            text = replace_once(text, '#include "OxcartPlane.h"', '#include "OxcartPlane.h"\n#include "Misc/FileHelper.h"\n#include "HAL/FileManager.h"\n#include "HAL/PlatformProcess.h"\n#include "Engine/GameViewportClient.h"\n#include "Widgets/SWindow.h"\n#include "GenericPlatform/GenericWindow.h"')
            text = replace_once(text, '\tApplyCamera(Dt);', '\tApplyCamera(Dt);\n\tRecordRedpointFrame(Dt);')
            text = replace_once(text, '\t\tSetActorLocation(HomeCm + S.P);', '\t\tRedpointRenderedTime = S.T;\n\t\tSetActorLocation(HomeCm + S.P);')
            text = replace_once(text, '\t\t\tS.Q = FQuat::Slerp(Buffer[i].Q, Buffer[i + 1].Q, A);', '\t\t\tS.Q = FQuat::Slerp(Buffer[i].Q, Buffer[i + 1].Q, A);\n\t\t\tS.T = FMath::Lerp(Buffer[i].T, Buffer[i + 1].T, A);')
            text = replace_once(text, '\tSuper::EndPlay(Reason);', '\tFinishSkyfallMetrics();\n\tSuper::EndPlay(Reason);')
            text = replace_once(text, '\tSuper::BeginPlay();', '''\tSuper::BeginPlay();
\tFParse::Value(FCommandLine::Get(), TEXT("RedpointMetrics="), RedpointMetricsPath);
\tFParse::Value(FCommandLine::Get(), TEXT("RedpointWindowReceipt="), RedpointWindowReceiptPath);
\tif (!RedpointMetricsPath.IsEmpty())
\t{
\t\tif (FPaths::FileExists(RedpointMetricsPath))
\t\t{
\t\t\tUE_LOG(LogTemp, Error, TEXT("SKYFALL: metrics output already exists"));
\t\t\tRedpointMetricsPath.Empty();
\t\t}
\t\telse
\t\t{
\t\t\tRedpointMetricsBuffer = TEXT("frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\\n");
\t\t\tFlushRedpointMetrics();
\t\t}
\t}
''')
            text += '\n' + (PACKAGE / 'resources/native-metrics.cpp').read_text(encoding='utf-8')
            # Only the generated viewer changes. Replace both the cube constructor
            # and its placement, including the hard-coded slope and stretch.
            first = text.index('\tRamp = CreateDefaultSubobject<UStaticMeshComponent>')
            last = text.index('\n}', first)
            text = text[:first] + '''\tLauncher = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("Hardhome"));
\tLauncher->SetupAttachment(Pivot);
\tLauncher->SetAbsolute(true, true, true);
\tLauncher->SetCollisionEnabled(ECollisionEnabled::NoCollision);
\tLauncher->SetVisibility(false);''' + text[last:]
            first = text.index('\tconst float A = FMath::DegreesToRadians(RampAngleDeg);')
            last = text.index('\tSock = FUdpSocketBuilder(TEXT("OxcartViz"))', first)
            text = text[:first] + '\tif (!bSkyfallWorkspace) ShowHardhome();\n\n' + text[last:]
            text += '\n' + (PACKAGE / 'resources/hardhome.cpp').read_text(encoding='utf-8')
            text += '\n' + (PACKAGE / 'resources/workspace.cpp').read_text(encoding='utf-8')
            text = replace_once(text, '\tSuper::BeginPlay();', '''\tSuper::BeginPlay();
\tbSkyfallWorkspace = FParse::Param(FCommandLine::Get(), TEXT("SkyfallWorkspace"));
\tbProfileOrbit = bSkyfallWorkspace && FParse::Param(FCommandLine::Get(), TEXT("SkyfallOrbit"));
    bFlatLocal = bSkyfallWorkspace && FParse::Param(FCommandLine::Get(), TEXT("SkyfallFlat"));
    bRedpointHudVisible = !bSkyfallWorkspace;''')
            text = replace_once(text, 'if (!BuildMeshFromStl())', 'if (!bSkyfallWorkspace && !BuildMeshFromStl())')
            text = replace_once(text, '\tSuper::Tick(Dt);', '\tSuper::Tick(Dt);\n\tPollWorkspace();')
            text = replace_once(text, 'const float D = Dist[CamMode] * ScaleF;', '''const float D = Dist[CamMode] * ScaleF * (bSkyfallWorkspace ? float(WorkspaceDistance / 300.) : 1.f);
    if (bProfileOrbit && RedpointRenderedTime >= 0.)
    {
        const double Angle = 0.5 * RedpointRenderedTime;
        const FVector Eye = P + WorkspaceDistance * FVector(FMath::Cos(Angle), FMath::Sin(Angle), .32);
        Cam->SetWorldLocationAndRotation(Eye, (P-Eye).Rotation());
        return;
    }
\tif (bSkyfallWorkspace && !bEverLive && CamMode == 0)
\t{
\t\tconst FVector Center = Launcher->IsVisible() ? P + FVector(0., 85., 0.) : P;
\t\tconst FVector Eye = Launcher->IsVisible() ?
\t\t    Center + FVector(1., .42, .26) * FMath::Max(D, 310.f) :
\t\t    P + FVector(0.82, -0.62, 0.42) * D;
\t\tCam->SetWorldLocationAndRotation(Eye, (Center - Eye).Rotation());
\t\treturn;
\t}''')
            text = replace_once(text, '#include "Common/UdpSocketBuilder.h"', '#include "Common/UdpSocketBuilder.h"\n#include "Interfaces/IPv4/IPv4Address.h"\n#include "Dom/JsonObject.h"\n#include "Serialization/JsonReader.h"\n#include "Serialization/JsonSerializer.h"\n#include "HAL/PlatformTime.h"')
            text = replace_once(text, '\tFParse::Value(FCommandLine::Get(), TEXT("OxcartScale="), ScaleF);',
                '\tFParse::Value(FCommandLine::Get(), TEXT("OxcartScale="), ScaleF);\n'
                '\tFParse::Value(FCommandLine::Get(), TEXT("RedpointCgX="), CgStlMm.X);\n'
                '\tFParse::Value(FCommandLine::Get(), TEXT("RedpointCgY="), CgStlMm.Y);\n'
                '\tFParse::Value(FCommandLine::Get(), TEXT("RedpointCgZ="), CgStlMm.Z);\n'
                '\tif (FParse::Param(FCommandLine::Get(), TEXT("RedpointVulcanVisual"))) CgStlMm = FVector(900.f, 0.f, 0.f);\n'
                '\tFParse::Value(FCommandLine::Get(), TEXT("RedpointPlaybackDelay="), PlaybackDelayS);\n'
                '\tPlaybackDelayS = FMath::Clamp(PlaybackDelayS, 0.0f, 0.25f);')
            # A missing Vulcan asset must never silently render the legacy EDF mesh.
            text = replace_once(text, 'if (StlPath.IsEmpty() || !FPaths::FileExists(StlPath))',
                'if (!FParse::Param(FCommandLine::Get(), TEXT("RedpointVulcanVisual")) && (StlPath.IsEmpty() || !FPaths::FileExists(StlPath)))')
            first = text.index('\tSock = FUdpSocketBuilder(TEXT("OxcartViz"))')
            last = text.index("\n}\n\nnamespace", first)
            text = text[:first] + '''\t// SKYFALL receives poses and read-only context; camera input stays local.
\tif (bSkyfallWorkspace) FParse::Value(FCommandLine::Get(), TEXT("SkyfallPosePort="), ListenPort);
\tSock = FUdpSocketBuilder(TEXT("RedpointViz")).AsNonBlocking().BoundToAddress(FIPv4Address(127, 0, 0, 1)).BoundToPort(ListenPort).WithReceiveBufferSize(1 << 20).Build();
\tFParse::Value(FCommandLine::Get(), TEXT("RedpointSession="), RedpointSession);
\tif (RedpointSession.Len() == 32)
\t{
\t\tCapSock = FUdpSocketBuilder(TEXT("RedpointStatus")).AsNonBlocking().BoundToAddress(FIPv4Address(127, 0, 0, 1)).BoundToPort(9006).WithReceiveBufferSize(1 << 16).Build();
\t\tUE_LOG(LogTemp, Display, TEXT("SKYFALL: status port 9006 %s"), CapSock ? TEXT("ready") : TEXT("FAILED"));
\t}
\tbAcrobatics = false;
\tUE_LOG(LogTemp, Display, TEXT("SKYFALL: pose port %d %s"), ListenPort, Sock ? TEXT("ready") : TEXT("FAILED"));
\tSetActorLocation(HomeCm + FVector(0, 0, RampBaseHeightCm));
''' + text[last:]
            first = text.index("void AOxcartPlane::TickInput(float Dt)")
            last = text.index("void AOxcartPlane::SendControls()", first)
            text = text[:first] + '''void AOxcartPlane::TickInput(float Dt)
{
\tif (APlayerController* PC = UGameplayStatics::GetPlayerController(this, 0))
\t{
\t\tconst auto Pressed = [&](FKey Key)
\t\t{
\t\t\tconst bool Down = PC->IsInputKeyDown(Key);
\t\t\tbool& Previous = PrevKeys.FindOrAdd(Key);
\t\t\tconst bool Edge = Down && !Previous; Previous = Down; return Edge;
\t\t};
\t\tif (Pressed(EKeys::C)) CamMode = (CamMode + 1) % 4;
\t\tif (Pressed(EKeys::One)) CamMode = 0;
\t\tif (Pressed(EKeys::Two)) CamMode = 1;
\t\tif (Pressed(EKeys::Three)) CamMode = 2;
\t\tif (Pressed(EKeys::Four)) CamMode = 3;
\t\tif (Pressed(EKeys::H)) bRedpointHudVisible = !bRedpointHudVisible;
\t}
}

''' + text[last:]
            first = text.index("void AOxcartPlane::ReceiveCaptions()")
            last = text.index("void AOxcartPlane::Tick(float Dt)", first)
            text = text[:first] + (PACKAGE / "resources/native-status.cpp").read_text(encoding="utf-8") + "\n\n" + text[last:]
            # The engine's cube/cone are one metre across, while these dimensions
            # already represent metres. Correct all four pinned instance scales.
            if text.count(" * 0.01f") != 4:
                raise ValueError("Pinned scenery scale anchors changed")
            text = text.replace(" * 0.01f", "")
            text = replace_once(text, "\tSendControls();\n", "")
            text = replace_once(text, "\telse if (bAcrobatics && !bEverLive) TickDemo(Dt);   // scripted demo only before the sim has ever connected; afterwards hold the last pose", "\t// No synthetic fallback: hold position while waiting or after telemetry stops.")
            text = replace_once(text, 'TArray<uint8> Buf; Buf.SetNumUninitialized(FMath::Min<uint32>(Size, 65507u));',
                'TArray<uint8>& Buf = PoseDatagram; Buf.SetNumUninitialized(FMath::Min<uint32>(Size, 65507u), EAllowShrinking::No);')
            text = replace_once(text, '#include "OxcartPlane.h"', '#include "OxcartPlane.h"\n#include "ProfilingDebugging/CpuProfilerTrace.h"')
            text = replace_once(text, 'if (!Sock) return false;', 'TRACE_CPUPROFILER_EVENT_SCOPE(SkyfallReceive);\n    if (!Sock) return false;')
            text = replace_once(text, 'if (Buffer.Num() > 120) Buffer.RemoveAt(0, Buffer.Num() - 120);',
                'if (Buffer.Num() > 120) Buffer.RemoveAt(0, Buffer.Num() - 120, EAllowShrinking::No);')
            text = replace_once(text, '|| Read < 52) continue;', '''|| Read <= 0) continue;
        if (bSkyfallWorkspace && Read == 20 && !FMemory::Memcmp(Buf.GetData(), "SFR1", 4))
        {
            int32 Gen;
            float Motion[3];
            FMemory::Memcpy(&Gen,Buf.GetData()+4,4);
            FMemory::Memcpy(Motion,Buf.GetData()+8,12);
            if (Gen == WorkspaceGeneration && FMath::IsFinite(Motion[0]) && FMath::IsFinite(Motion[1])
                && FMath::IsFinite(Motion[2]) && FMath::Abs(Motion[1])<2.e10f && FMath::Abs(Motion[2])<2.e10f)
            {
                if (!RotorFrames.IsEmpty() && RotorFrames.Last().X>=Motion[0]) RotorFrames.Reset();
                RotorFrames.Add(FVector(Motion[0],Motion[1],Motion[2]));
                if (RotorFrames.Num()>120) RotorFrames.RemoveAt(0);
            }
            continue;
        }
        if (bSkyfallWorkspace && Read == 20 && !FMemory::Memcmp(Buf.GetData(), "SFP1", 4))
        {
            MarkPause(Buf.GetData());
            continue;
        }
        // Private viewport only. Pose packets retain the original wire format.
        if (bSkyfallWorkspace && Read == 16 && !FMemory::Memcmp(Buf.GetData(), "SFE1", 4))
        {
            int32 Id; uint32 Seq; float Target;
            FMemory::Memcpy(&Id, Buf.GetData()+4, 4);
            FMemory::Memcpy(&Seq, Buf.GetData()+8, 4);
            FMemory::Memcpy(&Target, Buf.GetData()+12, 4);
            if (Id == WorkspaceGeneration && Seq == CompletedFlight + 1 && FMath::IsFinite(Target) && Target >= 0 && Buffer.Num())
            {
                WorkspaceEnd = Seq;
                WorkspaceTarget = Target;
            }
            continue;
        }
        if (Read < 52 || (PauseEdge & 1)) continue;''')
            text = replace_once(text, 'if (!bFin) continue;', '''if (!bFin) continue;
        if (bRebaseNextPose)
        {
            if (!Buffer.Num() || Tmp[0] <= Buffer.Last().T) continue;
            ClockOffset = 1.e9;
            bRebaseNextPose = false;
        }''')
            text = replace_once(text, 'S.T = Pkt[0];', '''S.T = Pkt[0];
        S.Controls = FVector(Pkt[8], Pkt[9], Pkt[10]);
        S.Received = FPlatformTime::ToSeconds64(FPlatformTime::Cycles64());''')
            text = replace_once(text, 'const double Tr = (Now - ClockOffset) - PlaybackDelayS;',
                '''const double Tr = ((PauseEdge & 1) || bRebaseNextPose)
            ? Buffer.Last().T : FMath::Max(bSkyfallWorkspace ? RedpointRenderedTime : -1.e9,
                double((Now - ClockOffset) - PlaybackDelayS));''')
            text = replace_once(text, 'RedpointRenderedTime = S.T;', '''RedpointRenderedTime = S.T;
        RenderedControls = S.Controls;
        if (bSkyfallWorkspace && RedpointMetricsCount < 2000000)
        {
            // Windows QPC, same epoch as Python perf_counter_ns. Sample the
            // selected lower interpolation endpoint, not the newest packet.
            SampleClock += FString::Printf(TEXT("%d,%u,%d,%.9f,%.9f,%.9f,%.9f\\n"),
                WorkspaceGeneration, CompletedFlight + 1, RedpointMetricsCount, Buffer[i].T,
                S.Received, FPlatformTime::ToSeconds64(FPlatformTime::Cycles64()), S.T);
        }''')
            text = replace_once(text, 'RecordRedpointFrame(Dt);', 'RecordRedpointFrame(Dt);\n\tFinishWorkspaceFlight();')
            text += '\n' + (PACKAGE / 'resources/articulation.cpp').read_text(encoding='utf-8')
            text = replace_once(text, 'TArray<FVector> FaceN;', '''const double Started = FPlatformTime::Seconds();
    double Decoded = Started;
    RigSource.Reset();
    if (bSkyfallWorkspace && bSkyfallRig)
    {
        const FString Path = StlPath + TEXT(".parts");
        if (IFileManager::Get().FileSize(*Path) > 16384 ||
            !FFileHelper::LoadFileToString(RigSource, *Path) || RigSource.IsEmpty()) return false;
    }
    const auto* Cached = PlaneCache.FindByPredicate([&](const FDecodedPlane& Entry)
    {
        return Entry.Scale == ScaleF && Entry.Cg == CgStlMm && Entry.Rig.Equals(RigSource, ESearchCase::CaseSensitive)
            && Entry.Bytes == Data;
    });
    const bool Reused = Cached != nullptr;
    if (Cached)
    {
        Verts = Cached->Points;
        Normals = Cached->Normals;
        Tris = Cached->Faces;
        Decoded = FPlatformTime::Seconds();
    }
    else
    {
    TArray<FVector> FaceN;''')
            text = replace_once(text, '// Smooth shading:', 'Decoded = FPlatformTime::Seconds();\n    // Smooth shading:')
            text = replace_once(text, 'Body->CreateMeshSection(0, Verts,', '''// Repartition against the checked source even on a warm selection.
        constexpr int64 Limit = 128LL << 20;
        const int64 Bytes = Data.GetAllocatedSize()+Verts.GetAllocatedSize()+Normals.GetAllocatedSize()
            +Tris.GetAllocatedSize()+RigSource.GetAllocatedSize();
        if (bSkyfallWorkspace && Bytes <= Limit)
        {
            FDecodedPlane Entry{CgStlMm, ScaleF, RigSource, MoveTemp(Data), Verts, Normals, Tris};
            if (Entry.Cost() <= Limit)
            {
                while (!PlaneCache.IsEmpty() && (PlaneCache.Num() >= 2 ||
                       PlaneCache.Last().Cost()+Entry.Cost() > Limit)) PlaneCache.RemoveAt(0);
                PlaneCache.Add(MoveTemp(Entry));
            }
        }
    }
    const double Smoothed = FPlatformTime::Seconds();
    if (bSkyfallWorkspace)
    {
        // Compute in body coordinates before separating rotors and surfaces.
        if (Verts.IsEmpty()) return false;
        const FBox Box(Verts);
        const FVector Min = Box.Min * ScaleF, Max = Box.Max * ScaleF;
        const FVector Extent(FMath::Max(FMath::Abs(Min.X),FMath::Abs(Max.X)),
                             FMath::Max(FMath::Abs(Min.Y),FMath::Abs(Max.Y)),
                             FMath::Max(FMath::Abs(Min.Z),FMath::Abs(Max.Z)));
        ChaseClearance = Extent.Size();
        if (!FMath::IsFinite(ChaseClearance) || ChaseClearance < .01 || ChaseClearance > 100000.) return false;
        ChaseClearance += 25.;
        FpvAnchor = FVector(Max.X + 20., FMath::Clamp(0., Min.Y, Max.Y), FMath::Lerp(Min.Z, Max.Z, .65));
    }
    Body->CreateMeshSection(0, Verts,''')
            text = replace_once(text, 'Body->CreateMeshSection(0, Verts,',
                '''if (!PartitionSkyfallMesh(Verts, Normals, Tris)) return false;
    const double Split = FPlatformTime::Seconds();
    Body->CreateMeshSection(0, Verts,''')
            text = replace_once(text, 'Body->SetRelativeScale3D(FVector(ScaleF));', '''Body->SetRelativeScale3D(FVector(ScaleF));
    if (bSkyfallWorkspace)
    {
        UE_LOG(LogTemp, Display, TEXT("SKYFALL mesh gen=%d hit=%d decode_ms=%.3f normals_cache_ms=%.3f partition_ms=%.3f submit_ms=%.3f"),
            WorkspaceGeneration, int32(Reused), (Decoded-Started)*1.e3, (Smoothed-Decoded)*1.e3,
            (Split-Smoothed)*1.e3, (FPlatformTime::Seconds()-Split)*1.e3);
    }''')
            text = replace_once(text, '\tApplyCamera(Dt);', '''\tSkyfallGear = FMath::FInterpConstantTo(SkyfallGear, bSkyfallGearDown ? 1.0 : 0.0, double(Dt), 0.5);
\tAnimateSkyfallParts();
\tif (!bSkyfallFree) ApplyCamera(Dt);''')
            text = replace_once(text, 'S.T = FMath::Lerp(Buffer[i].T, Buffer[i + 1].T, A);',
                'S.T = FMath::Lerp(Buffer[i].T, Buffer[i + 1].T, A);\n            S.Controls = FMath::Lerp(Buffer[i].Controls, Buffer[i + 1].Controls, A);')
            text = replace_once(text, 'FVector(34.f, 0.f, 9.f) * ScaleF',
                                '(bSkyfallWorkspace ? FpvAnchor : FVector(34.f, 0.f, 9.f) * ScaleF)')
            text = replace_once(text, 'const FVector Target = P - FwdSmooth * D + FVector(0, 0, D * 0.3f);',
                '''const double Follow = bSkyfallWorkspace ? FMath::Max(double(D), ChaseClearance) : double(D);
    const FVector Target = P - FwdSmooth * Follow + FVector(0, 0, Follow * 0.3);''')
            text = replace_once(text, 'Cam->SetWorldLocationAndRotation(CamPos, (P - CamPos).Rotation());',
                '''if (bSkyfallWorkspace && FVector::DistSquared(CamPos,P)<FMath::Square(ChaseClearance))
    {
        const FVector Delta=CamPos-P;
        CamPos=P+(Delta.IsNearlyZero() ? FVector::UpVector : Delta.GetSafeNormal())*ChaseClearance;
    }
    Cam->SetWorldLocationAndRotation(CamPos, (P - CamPos).Rotation());''')
            text = replace_once(text, 'const int32 N = 200;', 'const int32 N = bSkyfallWorkspace ? 0 : 200;')
            text = replace_once(text, 'Ground->CreateMeshSection(0, V,', 'if (!bSkyfallWorkspace) Ground->CreateMeshSection(0, V,')
            text = replace_once(text, 'const float R = 2000000.f;', 'const float R = bSkyfallWorkspace ? 16000000.f : 2000000.f;')
            text = replace_once(text, '// ---- instanced trees and buildings',
                                'if (bFlatLocal) return;\n    // ---- instanced trees and buildings')
            # Keep the horizon below all detailed valleys. Flat mode uses home height.
            text = replace_once(text, 'Ground->CreateMeshSection(1,', 'const float FloorZ = bSkyfallWorkspace ? (bFlatLocal ? 0.f : -750.f) : -300.f;\n    Ground->CreateMeshSection(1,')
            if text.count('R, -300)') != 4:
                raise ValueError("Pinned ground plane changed")
            text = text.replace('R, -300)', 'R, FloorZ)')
            text = replace_once(text, 'if (!bSkyfallFree) ApplyCamera(Dt);',
                                'StreamLocalTerrain();\n    if (!bSkyfallFree) ApplyCamera(Dt);')
            text += '\n' + (PACKAGE / 'resources/local-terrain.cpp').read_text(encoding='utf-8')
            text = replace_once(text, 'if (Pressed(EKeys::C))', '''if (bSkyfallWorkspace)
        {
            if (Pressed(EKeys::LeftBracket)) Cam->SetFieldOfView(FMath::Max(45.f,Cam->FieldOfView-5.f));
            if (Pressed(EKeys::RightBracket)) Cam->SetFieldOfView(FMath::Min(115.f,Cam->FieldOfView+5.f));
            if (Pressed(EKeys::G)) bSkyfallGearDown = !bSkyfallGearDown;
            if (Pressed(EKeys::F)) bSkyfallFree = !bSkyfallFree;
            if (bSkyfallFree)
            {
                const auto KeyAxis = [&](FKey A, FKey B)
                { return double(PC->IsInputKeyDown(A))-double(PC->IsInputKeyDown(B)); };
                FRotator Aim = Cam->GetComponentRotation();
                Aim.Yaw += KeyAxis(EKeys::Right,EKeys::Left)*Dt*75.;
                Aim.Pitch = FMath::Clamp(Aim.Pitch+KeyAxis(EKeys::Up,EKeys::Down)*Dt*75.,-89.,89.);
                const FVector Local(KeyAxis(EKeys::W,EKeys::S), KeyAxis(EKeys::D,EKeys::A), KeyAxis(EKeys::E,EKeys::Q));
                CamPos = Cam->GetComponentLocation()+Aim.RotateVector(Local)*WorkspaceDistance*Dt;
                Cam->SetWorldLocationAndRotation(CamPos,Aim);
            }
        }
        if (Pressed(EKeys::C))''')
        elif path.name == "OxcartHUD.cpp":
            text = (PACKAGE / "resources/native-hud.cpp").read_text(encoding="utf-8")
        (module / path.name).write_text(text, encoding="utf-8")

    build = module / "UEReferenceApp.Build.cs"
    text = build.read_text(encoding="utf-8-sig")
    active = re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.DOTALL)
    missing = [name for name in ("ProceduralMeshComponent", "Sockets", "Networking", "Json", "SlateCore", "ApplicationCore") if f'"{name}"' not in active]
    if missing:
        # The supplied project may format its dependency array differently. Add
        # one independent call inside its module constructor, after base(Target).
        pattern = r'(public\s+UEReferenceApp\s*\(\s*ReadOnlyTargetRules\s+Target\s*\)\s*:\s*base\(Target\)\s*\{)'
        addition = '\n\t\tPublicDependencyModuleNames.AddRange(new string[] { ' + ', '.join(f'"{n}"' for n in missing) + ' });'
        text, count = re.subn(pattern, lambda m: m[1] + addition, text, count=1)
        if count != 1: raise ValueError("Reference module constructor changed; inspect the SKYFALL copy")
        build.write_text(text, encoding="utf-8")
    path = project / "UEReferenceApp.uproject"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    plugins = data.setdefault("Plugins", [])
    plugin = next((p for p in plugins if p["Name"] == "ProceduralMeshComponent"), None)
    if plugin is None: plugins.append({"Name": "ProceduralMeshComponent", "Enabled": True})
    else: plugin["Enabled"] = True
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (project / 'redpoint-viewer.json').write_text(json.dumps({'schema_version': 1, 'fidelity_version': 1, 'vulcan_visual_version': 1, 'window_receipt_version': 1, 'shutdown_version': 1, 'workspace_version': 1, 'workspace_finish': 1, 'workspace_pause': 1, 'workspace_parts': 1, 'workspace_drawn': 1, 'workspace_reply_retry': 1, 'workspace_camera': 1, 'workspace_tiles': 1, 'workspace_tile_budget': 1, 'workspace_scene_ready': 1, 'hardhome_fw05': 1})+'\n')


def install_cesium_overlay(project):
    """Add owned geographic adapters to the freshly copied reference project."""
    module = Path(project) / 'Source/UEReferenceApp'
    for name in ('RedpointWorld.h', 'RedpointWorld.cpp', 'RedpointGeoMath.h', 'RedpointWeatherMath.h'):
        (module / name).write_bytes((PACKAGE / 'resources' / name).read_bytes())
    header = module / 'OxcartPlane.h'
    text = header.read_text()
    text = replace_once(text, 'class UProceduralMeshComponent;', 'class URedpointWorld;\nclass UProceduralMeshComponent;')
    text = replace_once(text, '\t// ---- read by the HUD', '\tUPROPERTY() TObjectPtr<URedpointWorld> RedpointWorld;\n\t// ---- read by the HUD')
    header.write_text(text)
    path = module / 'OxcartPlane.cpp'
    text = path.read_text()
    text = replace_once(text, '#include "OxcartPlane.h"', '#include "OxcartPlane.h"\n#include "RedpointWorld.h"')
    text = replace_once(text, '\tRootComponent = Pivot;', '\tRootComponent = Pivot;\n\tRedpointWorld = CreateDefaultSubobject<URedpointWorld>(TEXT("RedpointWorld"));')
    text = replace_once(text, '\t// Home = real ground.', '\tRedpointWorld->Initialize();\n\tif (!RedpointWorld->Enabled)\n\t{\n\t// Home = real ground.')
    text = replace_once(text, '\tBuildTerrain();', '\tBuildTerrain();\n\t}\n\telse { HomeCm = FVector::ZeroVector; }')
    text = replace_once(text, 'if (!bSkyfallWorkspace) ShowHardhome();',
                        'if (!bSkyfallWorkspace && !RedpointWorld->Enabled) ShowHardhome();')
    text = replace_once(text, '\tSetActorLocation(HomeCm + FVector(0, 0, RampBaseHeightCm));',
        '\tSetActorLocation(RedpointWorld->Enabled ? RedpointWorld->Position(FVector(0, 0, RampBaseHeightCm)) : HomeCm + FVector(0, 0, RampBaseHeightCm));')
    text = replace_once(text, '\t\tSetActorLocation(HomeCm + S.P);\n\t\tRot = S.Q;',
        '\t\tconst FVector Location = RedpointWorld->Enabled ? RedpointWorld->Position(S.P) : HomeCm + S.P;\n'
        '\t\tSetActorLocation(Location);\n\t\tRot = RedpointWorld->Enabled ? RedpointWorld->Rotation(S.Q, Location) : S.Q;')
    path.write_text(text)
    path = module / 'OxcartHUD.cpp'
    text = path.read_text().replace('#include "OxcartPlane.h"', '#include "OxcartPlane.h"\n#include "RedpointWorld.h"')
    text = replace_once(text, '    // Caption is the observed STATUSTEXT',
        '    if (Plane->RedpointWorld && Plane->RedpointWorld->Enabled)\n'
        '    {\n        DrawRect(Panel, 12*S, 190*S, 760*S, 30*S);\n'
        '        Label(Plane->RedpointWorld->Display, 26*S, 197*S, NoticeInk, 0.8f);\n    }\n\n'
        '    // Caption is the observed STATUSTEXT')
    text = text.replace('const float Y = 205*S;', 'const float Y = 235*S;')
    # Keep bottom-of-screen Cesium attribution unobscured by our panels.
    text = text.replace('const float Bottom = H - 150*S;', 'const float Bottom = H - 185*S;')
    for n in (117, 107, 79, 55, 31): text = text.replace(f'H-{n}*S', f'H-{n+35}*S')
    path.write_text(text)
    build = module / 'UEReferenceApp.Build.cs'
    text = build.read_text()
    if '"CesiumRuntime"' not in re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.DOTALL):
        text = replace_once(text, '"Json"', '"Json", "CesiumRuntime"')
    build.write_text(text)
    path = Path(project) / 'UEReferenceApp.uproject'
    data = json.loads(path.read_text())
    data['Plugins'] = [p for p in data.get('Plugins', []) if p['Name'] != 'CesiumForUnreal']
    data['Plugins'].append({'Name': 'CesiumForUnreal', 'Enabled': True})
    path.write_text(json.dumps(data, indent=2) + '\n')
    # SunSky expects extended exposure, as specified by the Cesium quickstart.
    config = Path(project) / 'Config/DefaultEngine.ini'
    config.parent.mkdir(exist_ok=True)
    with config.open('a', encoding='utf-8') as stream:
        stream.write('\n[/Script/Engine.RendererSettings]\nr.DefaultFeature.AutoExposure.ExtendDefaultLuminanceRange=True\n')
    (Path(project) / 'redpoint-viewer.json').write_text(json.dumps({'schema_version': 1, 'cesium_version': '2.31.0', 'fidelity_version': 1, 'vulcan_visual_version': 1, 'weather_visuals_version': 3, 'window_receipt_version': 1, 'shutdown_version': 1}) + '\n')
