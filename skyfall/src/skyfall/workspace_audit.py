"""Score a closed workspace without letting a lifecycle error erase flight evidence."""
from __future__ import annotations

import json
import math

from .viewer_metrics import summarize, verify_shutdown


def audit(directory, pid, shutdown, expected, errors=()):
    failures = list(errors)
    frames = directory / "viewer-frames.csv"
    outcomes = []
    if (shutdown.get("status") != "graceful" or shutdown.get("exit_code") != 0
            or shutdown.get("stop_requests") != ["stop-file"] or not shutdown.get("released")
            or shutdown.get("supported") is not True):
        failures.append("Unconfirmed viewer lifecycle")
    try:
        if verify_shutdown(frames, pid) != shutdown.get("frames"):
            failures.append("Supervisor frame count mismatch")
    except (OSError, ValueError) as exc:
        failures.append(str(exc))
    try:
        receipts = (directory / "intervals.jsonl").read_text(encoding="ascii").splitlines()
    except OSError:
        receipts = []
    if len(receipts) != len(expected) or not expected:
        failures.append("Incomplete or unexpected receipt set")
    end = 0
    for i, (title, generation, bounds, folder) in enumerate(expected):
        item = dict(name=title, generation=generation, frames=bounds)
        outcomes.append(item)
        try:
            receipt = json.loads(receipts[i])
            if (not isinstance(receipt, dict) or receipt.get("sequence") != i+1
                    or receipt.get("generation") != generation or receipt.get("frames") != bounds
                    or not bounds or bounds[0] < end):
                raise ValueError("Missing, overlapping or mismatched finish receipt")
            result = summarize(frames, frame_range=bounds)
            end = bounds[1]
            item["metrics"] = result
            if folder is not None:
                (folder / "viewport-timing.json").write_text(json.dumps(result, indent=2), encoding="ascii")
            if result["status"] != "passed" or result["hitches"]["investigate"]:
                failures.append(f"{title} needs timing review")
            # Check the terminal tick against the actual float32 pose on the wire.
            from struct import pack, unpack
            target = unpack("<f", pack("<f", receipt["target_s"]))[0]
            if not math.isclose(result["last_rendered_s"], target, rel_tol=0., abs_tol=1.e-6):
                raise ValueError("Final rendered pose mismatch")
        except (OSError, ValueError, TypeError, IndexError, KeyError, OverflowError) as exc:
            item["error"] = str(exc)
            failures.append(f"{title} receipt or metrics error")
    report = dict(pid=pid, shutdown=shutdown, intervals=outcomes, failures=failures,
                  status="failed" if failures else "passed")
    (directory / "workspace-audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
