"""Serial, isolated cold/warm desktop comparison. No changes to the working cache."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import uuid


def score(directory):
    life = json.loads((directory/"lifecycle.json").read_bytes())
    verdict = json.loads((directory/"workspace-audit.json").read_bytes())
    marks = {}
    for row in life["events"]:
        marks.setdefault(row["event"], row["monotonic_ns"])
    elapsed = {name:round((marks[name]-marks["start"])/1.e9, 4)
               for name in ("desktop-usable","engine","attached","listener","accepted","ready","first-pose")}
    elapsed["shutdown"] = (marks["exit"]-marks["stop-file"])/1.e9
    return dict(pid=life["pid"], status=verdict["status"], seconds=elapsed,
                viewport=verdict["intervals"][0]["metrics"]["resolutions"],
                windows=len(verdict["intervals"]), shutdown=life["shutdown"])


GPU_FIELDS = ("name", "driver_version", "memory.used", "memory.total",
              "temperature.gpu", "utilization.gpu", "pstate", "clocks.gr", "power.draw", "enforced.power.limit")


def gpu_sample():
    """One board-wide snapshot for context, never attributed to one process."""
    utility = Path(os.environ.get("SystemRoot", ""))/"System32"/"nvidia-smi.exe"
    if not utility.is_absolute() or not utility.is_file():
        return None
    try:
        cmd = [str(utility), "--format=csv,noheader,nounits",
               "--query-gpu=" + ",".join(GPU_FIELDS)]
        data = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=3,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        return data.stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.add_argument("--pairs", type=int, choices=range(1,11), default=5)
    parser.add_argument("--cooked", type=Path)
    parser.add_argument("--conditions", default="unspecified",
                        help="Power mode, GPU, engine build, workload and other comparison conditions.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    dest = root/".runs"/("series-"+uuid.uuid4().hex)
    dest.mkdir(parents=True)
    cmd = [sys.executable, "-I", "-B", "-u", str(root/"scripts/check_flight_workspace.py"),
           "--run", "--replay"]
    if args.cooked:
        cmd.extend(["--cooked", str(args.cooked.resolve(strict=True))])
    results = []
    print(dest, flush=True)
    for pair in range(args.pairs):
        label = uuid.uuid4().hex
        cache = root/".runtime/BenchmarkDDC"/label
        if cache.exists():
            raise FileExistsError(cache)
        for mode in ("cold","warm"):
            target = dest/f"{pair}-{mode}"
            target.mkdir()
            entry = dict(pair=pair, mode=mode, cache=label, status="failed")
            results.append(entry)
            with (target/"checker.log").open("xb") as log:
                child = subprocess.Popen(cmd+["--cache",label], cwd=root, stdout=log,
                    stderr=subprocess.STDOUT, env=dict(os.environ, SKYFALL_RUNS=str(target)))
                next_gpu = 0.
                while child.poll() is None:
                    if time.monotonic() >= next_gpu:
                        snapshot = gpu_sample()
                        if snapshot:
                            with (target/"gpu.jsonl").open("a", encoding="ascii") as stream:
                                print(json.dumps(dict(at=time.monotonic(), columns=GPU_FIELDS,
                                                      boards=snapshot)), file=stream)
                        next_gpu = time.monotonic()+5.
                    try:
                        import psutil
                        parent = psutil.Process(child.pid)
                        rows = []
                        for proc in [parent]+parent.children():
                            rows.append(dict(at=time.monotonic(), pid=proc.pid, rss=proc.memory_info().rss,
                                             threads=proc.num_threads(), handles=proc.num_handles()))
                        with (target/"resources.jsonl").open("a", encoding="ascii") as stream:
                            print(json.dumps(rows),file=stream)
                    except (ImportError, OSError, AttributeError):
                        # GPU sampling is independent of optional process counters.
                        pass
                    except psutil.Error:
                        pass
                    time.sleep(1.)
                entry["exit_code"] = child.wait()
            try:
                viewport, = target.glob("viewport-*")
                entry.update(score(viewport))
                if entry["exit_code"] or entry["windows"] != 4:
                    entry["status"] = "failed"
            except (OSError, ValueError, IndexError, KeyError) as exc:
                entry.update(error=str(exc))
            print(entry, flush=True)
            summary = {}
            for kind in ("cold","warm"):
                ready = [e["seconds"]["ready"] for e in results if e["mode"]==kind and "seconds" in e]
                if ready:
                    summary[kind] = dict(n=len(ready), median_s=statistics.median(ready), worst_s=max(ready))
            report = dict(platform=platform.platform(), conditions=args.conditions, ready=summary, trials=results)
            (dest/"series.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
            if not entry.get("shutdown",{}).get("released"):
                return 1
    return int(any(item["status"]!="passed" for item in results))


if __name__=="__main__":
    raise SystemExit(main())
