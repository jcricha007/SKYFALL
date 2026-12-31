"""Join pilot, pose and Unreal selection times. No physical-display assumptions."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import statistics
import struct

from .viewer_metrics import summarize


def pause_timing(frames, receipt):
    """Raw results always survive. Only validated native edge pairs may remove a hold."""
    gen, seq = receipt["generation"], receipt["sequence"]
    start, end = receipt["frames"]
    count = receipt.get("pause_edges", 0)
    raw = summarize(frames, frame_range=[start, end])
    result = dict(raw=raw)
    if count == 0:
        return dict(result, pause_aware=raw)
    try:
        cursor, edges, holds = start, [], []
        with frames.with_suffix(".csv.pauses").open("r", encoding="ascii") as stream:
            for line in stream:
                g, s, edge, frame, target = line.split()
                if (int(g), int(s)) != (gen, seq):
                    continue
                frame, target = int(frame), float(target)
                if (int(edge) != len(edges)+1 or not cursor <= frame < end
                        or not math.isfinite(target) or target < 0):
                    raise ValueError("Invalid pause evidence")
                if len(edges) % 2:
                    if target != edges[-1][1]:
                        raise ValueError("Resume changed the held pose")
                    holds.append((cursor, frame, target))
                edges.append((frame, target))
                cursor = frame
        if len(edges) != count or count % 2:
            raise ValueError("Incomplete pause pair")
        result["pause_aware"] = summarize(frames, frame_range=[start, end], _holds=holds)
    except (OSError, ValueError) as exc:
        result["pause_aware"] = dict(status="inconclusive", error=str(exc))
    return result


def control_path(folder, frames, receipt):
    """Use the first selection of each lower endpoint. Report unmatched samples."""
    stages = {}
    samples = {}
    def delta(key, first, last):
        ms = (last-first)*1.e-6
        if not math.isfinite(ms) or ms < -.002:
            raise ValueError("Control clocks disagree")
        stages.setdefault(key, []).append(max(0., ms))

    with (folder/"controls.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            stamp = row["timing"]
            wire = struct.unpack("<f", struct.pack("<f", row["t"]))[0]
            if "winmm_begin_ns" in stamp:
                delta("winmm", stamp["winmm_begin_ns"], stamp["winmm_end_ns"])
                delta("read_to_accept", stamp["winmm_end_ns"], stamp["accepted_ns"])
            delta("accept_to_apply", stamp["accepted_ns"], stamp["applied_ns"])
            delta("apply_to_send", stamp["applied_ns"], stamp["pose_sent_ns"])
            samples[round(wire, 7)] = stamp
    total = len(samples)
    with frames.with_suffix(".csv.samples").open(encoding="ascii") as stream:
        for g, s, frame, pose, received, selected, rendered in csv.reader(stream):
            if (int(g), int(s)) != (receipt["generation"], receipt["sequence"]):
                continue
            if not receipt["frames"][0] <= int(frame) < receipt["frames"][1]:
                raise ValueError("Selection outside the recorded flight")
            stamp = samples.pop(round(float(pose), 7), None)
            if stamp:
                delta("send_to_receive", stamp["pose_sent_ns"], float(received)*1.e9)
                delta("receive_to_selection", float(received)*1.e9, float(selected)*1.e9)
                delta("accept_to_selection", stamp["accepted_ns"], float(selected)*1.e9)
    return dict(samples=total, selected=total-len(samples), unmatched=len(samples),
                scope="Windows QPC to first lower endpoint selection. Display latency excluded.",
                ms={k:dict(median=statistics.median(v), p95=sorted(v)[math.ceil(.95*len(v))-1],
                           worst=max(v)) for k,v in stages.items()})


def review(folder):
    folder = Path(folder)
    record = json.loads((folder/"workspace.json").read_bytes())
    directory = Path(record["viewport_directory"])
    frames = directory/"viewer-frames.csv"
    from .viewer_metrics import verify_shutdown
    verify_shutdown(frames, record["viewer_pid"])
    with (directory/"intervals.jsonl").open(encoding="ascii") as stream:
        matches = [item for item in map(json.loads, stream) if item["generation"] == record["generation"]
                   and item["frames"] == record["frames"]]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous receipt")
    result = pause_timing(frames, matches[0])
    result["controls"] = control_path(folder, frames, matches[0])
    return result


if __name__ == "__main__":
    import sys
    print(json.dumps(review(sys.argv[1]), indent=2, allow_nan=False))
