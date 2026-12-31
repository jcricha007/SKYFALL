"""Opt-in local Unreal capture settings and independent presentation evidence."""
from __future__ import annotations

import csv
import math
import os
from pathlib import Path

SIZES = {"1080p": (1920, 1080), "1440p": (2560, 1440)}


def viewport():
    label = os.getenv("SKYFALL_BENCH_SIZE", "embedded")
    if label == "embedded":
        return None
    if label not in SIZES:
        raise ValueError("Choose embedded, 1080p or 1440p.")
    return SIZES[label]


def capture(command, directory):
    args = list(command)
    if os.getenv("SKYFALL_BENCH_TRACE") == "1":
        args = [arg for arg in args if arg.lower() != "-notrace"]
        args.extend(["-trace=cpu,frame,gpu,bookmark,log,stats",
                     f"-tracefile={directory/'workspace.utrace'}", "-statnamedevents"])
    if os.getenv("SKYFALL_BENCH_ORBIT") == "1":
        args.append("-SkyfallOrbit")
    if os.getenv("SKYFALL_BENCH_FLAT") == "1":
        args.append("-SkyfallFlat")
    if os.getenv("SKYFALL_BENCH_NO_SHADOWS") == "1":
        # One variable at a time. Never reduce internal rendering resolution.
        args = [arg+",r.ShadowQuality 0" if arg.startswith("-ExecCmds=") else arg for arg in args]
    size = viewport()
    if size:
        args = [arg for arg in args if not arg.lower().startswith(("-resx=", "-resy="))]
        args.extend([f"-ResX={size[0]}", f"-ResY={size[1]}", "-ForceRes"])
        args = [arg+",r.DynamicRes.OperationMode 0,r.ScreenPercentage 100"
                if arg.startswith("-ExecCmds=") else arg for arg in args]
    return args


def verify_capture(directory, intervals):
    size = viewport()
    if size:
        for item in intervals:
            if item.get("metrics", {}).get("resolutions") != [size]:
                raise ValueError("Measured viewport does not match the requested benchmark size.")
    if os.getenv("SKYFALL_BENCH_TRACE") == "1":
        path = directory/"workspace.utrace"
        if not path.is_file() or path.stat().st_size < 1024:
            raise ValueError("No Unreal Insights capture. Check trace support.")


def presented(path, pid, chain):
    """Read a pre-trimmed, single-flight PresentMon CSV. Reject submit-only exports."""
    values = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["ProcessID"] != str(pid) or row["SwapChainAddress"] != chain:
                continue
            raw = row.get("MsBetweenDisplayChange")
            if not raw:
                raise ValueError("Missing display interval")
            ms = float(raw)
            if not math.isfinite(ms) or ms <= 0:
                raise ValueError("Invalid display interval")
            values.append(ms)
    if len(values) < 120:
        raise ValueError("Need at least 120 displayed intervals.")
    values.sort()
    p50, p95, p99 = [values[math.ceil(len(values)*p)-1] for p in (.5,.95,.99)]
    return dict(displayed=len(values), p50_ms=p50, p95_ms=p95, p99_ms=p99,
                max_ms=values[-1], over_budget=sum(ms>33.34 for ms in values),
                intervals_in_target=p95<=18 and p99<=33.34,
                scope="Displayed intervals only. Verify terminal poses and viewport separately.")
