"""Read-only coverage review for exported civil-simulator airdata."""

import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

MAX_BYTES = 2 * 1024 * 1024
MAX_SAMPLES = 20_000
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,95}\Z")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate airdata JSON key")
        result[key] = value
    return result


def _number(value, label, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number in [{minimum}, {maximum}]")
    return float(value)


def _pin(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
        raise ValueError("Choose a regular airdata file no larger than 2 MiB")
    # Nonblocking open prevents a replaced FIFO from hanging the review on POSIX.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or not stat.S_ISREG(opened.st_mode):
            raise ValueError("Airdata source changed while opening")
        raw = stream.read(MAX_BYTES + 1)
        end = os.fstat(stream.fileno())
    after = path.lstat()
    if (len(raw) > MAX_BYTES or len(raw) != info.st_size
            or not os.path.samestat(info, after)
            or (info.st_size, info.st_mtime_ns) != (end.st_size, end.st_mtime_ns)
            or (end.st_size, end.st_mtime_ns) != (after.st_size, after.st_mtime_ns)):
        raise ValueError("Airdata source changed while reading")
    return raw


def review_airdata(path, *, alpha_threshold_deg, max_sample_gap_s):
    """Summarize observed alpha without inferring values between missing samples."""
    threshold = _number(alpha_threshold_deg, "Review threshold (deg)", 0, 180)
    max_gap = _number(max_sample_gap_s, "Maximum sample gap (s)", 0.001, 60)
    raw = _pin(Path(path))
    try:
        capture = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid airdata JSON") from exc
    if (type(capture) is not dict or set(capture) != {"schema_version", "source", "samples"}
            or type(capture["schema_version"]) is not int or capture["schema_version"] != 1
            or type(capture["source"]) is not str or NAME.fullmatch(capture["source"]) is None):
        raise ValueError("Expected version-1 airdata with a short source label")
    samples = capture["samples"]
    if type(samples) is not list or not 2 <= len(samples) <= MAX_SAMPLES:
        raise ValueError("Airdata requires between 2 and 20,000 samples")
    previous = None
    first = None
    maximum = None
    gaps = 0
    longest_gap = None
    count_above = 0
    above_span = 0.0
    for sample in samples:
        if type(sample) is not dict or set(sample) != {"time_s", "alpha_deg"}:
            raise ValueError("Each sample requires time_s and alpha_deg, not pitch or inferred alpha")
        time = _number(sample["time_s"], "time_s", 0, 86400)
        alpha = _number(sample["alpha_deg"], "alpha_deg", -180, 180)
        above = alpha >= threshold
        count_above += above
        if maximum is None or alpha > maximum[1]:
            maximum = (time, alpha)
        if first is None:
            first = time
        else:
            dt = time - previous[0]
            if dt <= 0:
                raise ValueError("Airdata timestamps must increase strictly")
            if dt > max_gap:
                gaps += 1
                if longest_gap is None or dt > longest_gap[2]:
                    longest_gap = (previous[0], time, dt)
            elif above and previous[1]:
                above_span += dt
        previous = (time, above)
    return {
        "schema_version": 1, "source_label": capture["source"],
        "source_sha256": sha256(raw).hexdigest(),
        "review_status": "gapped_capture" if gaps else "observations_available",
        "confidence": "not_assessed",
        "samples": len(samples), "observed_span_s": previous[0] - first,
        "threshold_deg": threshold, "max_sample_gap_s": max_gap, "long_gaps": gaps,
        "longest_gap": None if longest_gap is None else {
            "before_time_s": longest_gap[0], "after_time_s": longest_gap[1],
            "duration_s": longest_gap[2],
        },
        "maximum_observed_alpha_deg": maximum[1], "maximum_observed_at_s": maximum[0],
        "sample_count_at_or_above_threshold": count_above,
        "bracketed_span_at_or_above_threshold_s": above_span,
        "scope": "Sampled simulator airdata only; no inferred stall, control action, or predicted response.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--alpha-threshold-deg", required=True, type=float)
    parser.add_argument("--max-sample-gap-s", required=True, type=float)
    parser.add_argument("--output", type=Path, help="Save a new UTF-8 JSON report without replacing a file")
    args = parser.parse_args(argv)
    try:
        result = review_airdata(args.capture, alpha_threshold_deg=args.alpha_threshold_deg,
                                max_sample_gap_s=args.max_sample_gap_s)
        encoded = json.dumps(result, indent=2, allow_nan=False)
        if args.output is not None:
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded + "\n")
    except (OSError, TypeError, ValueError, OverflowError) as exc:
        print(f"Airdata review refused: {exc}", file=sys.stderr)
        return 2
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
