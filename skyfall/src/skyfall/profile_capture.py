"""Opt-in local Unreal capture settings and independent presentation evidence."""
from __future__ import annotations

import csv
import json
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
    evidence = directory/"benchmark.json"
    if intervals and evidence.is_file():
        terrain = json.loads(evidence.read_bytes()).get("terrain") or {}
        if "first_grid_frame" in terrain and not terrain.get("flat"):
            start = intervals[0]["frames"][0]
            ready = terrain["first_grid_frame"]
            if type(ready) is not int or ready < 0 or start - ready < 24:
                raise ValueError("Flight began before terrain and 24 stable frames were ready.")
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


def record_run(directory, pid, args):
    """Retain actual terrain work separately from requested benchmark flags."""
    path = directory/"viewer-frames.csv.terrain"
    try:
        counters = json.loads(path.read_bytes()) if path.is_file() else None
        metadata = dict(schema_version=1, pid=pid, size=args.size, orbit=args.orbit,
                        trace=args.trace, flat=args.flat, no_shadows=args.no_shadows,
                        rate=args.route_rate, leg_s=args.leg if args.route_rate else None,
                        swaps=args.swaps, viewer="game" if args.cooked else "editor",
                        terrain=counters)
        (directory/"benchmark.json").write_text(json.dumps(metadata, allow_nan=False, indent=2),
                                                 encoding="ascii")
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("Cannot preserve benchmark settings and terrain counters.") from exc
    if counters is None and not args.route_rate:
        return  # Older viewers still support ordinary aircraft checks.
    if (not isinstance(counters, dict) or counters.get("pid") != pid or counters.get("flat") is not args.flat
            or any(type(counters.get(k)) is not int or counters[k] < 0
                   for k in ("published", "slices", "discarded", "reply_retries"))
            or any(type(counters.get(k)) not in (int, float) or not math.isfinite(counters[k]) or counters[k] < 0
                   for k in ("max_slice_ms", "max_submit_ms", "max_poll_ms"))):
        raise ValueError("Missing or mismatched native terrain counters. Rebuild the workspace viewer.")
    if args.flat:
        if counters["slices"] or counters["published"]:
            raise ValueError("Flat comparison generated terrain.")
    elif args.route_rate and (counters["published"] <= 81 or counters["slices"] < counters["published"]):
        raise ValueError("The route did not page terrain beyond the initial grid.")
