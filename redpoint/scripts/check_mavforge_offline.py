"""Opt-in MAVForge smoke check using only an internally generated bench log."""

from __future__ import annotations

import argparse
import json
import struct
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

MAVFORGE_VERSION = "0.3.0"
SAMPLE_VALUES = (7, 11, 17)
SAMPLE_UTC_US = 1_700_000_000_000_000
MESSAGE_NAME = "NAMED_VALUE_INT"
# Match the public common message for the positive control. For the second
# inspection only, rename the value field, retaining its type and position.
DIALECT_XML = """<mavlink><version>3</version><messages>
  <message id="252" name="NAMED_VALUE_INT">
    <field type="uint32_t" name="time_boot_ms"/>
    <field type="char[10]" name="name"/>
    <field type="int32_t" name="{field}"/>
  </message>
</messages></mavlink>"""


class PilotError(RuntimeError):
    """The pinned tool or the expected fixture result was unavailable."""


def _summarize(kind: str, report: dict) -> dict:
    if kind != "tlog" or report["noise_bytes"] != 0 or len(report["messages"]) != 1:
        raise PilotError("Expected one message type in a cleanly framed synthetic .tlog.")
    row = report["messages"][0]
    if row["name"] != MESSAGE_NAME or row["frames"] != len(SAMPLE_VALUES) or report["frames"] != row["frames"]:
        raise PilotError("Unexpected message name or frame count in the synthetic log.")
    return {
        "frames": report["frames"],
        "decoded": row["crc_ok"],
        "checksum_mismatches": row["crc_bad"],
        "findings": [finding["code"] for finding in report["findings"]],
    }


def run_pilot() -> dict:
    """Run offline on one generated log, with and without a matching schema."""
    install_hint = f"Use a separate environment with mavforge=={MAVFORGE_VERSION}."
    try:
        installed_version = version("mavforge")
    except PackageNotFoundError:
        raise PilotError(install_hint) from None
    if installed_version != MAVFORGE_VERSION:
        raise PilotError(f"Found MAVForge {installed_version}; {install_hint}")

    try:
        from mavforge.inspector import InspectError, Inspector, inspect_file
        from mavforge.xmlio import parse_dialect_string
        from pymavlink.dialects.v20 import common
    except ImportError:
        raise PilotError(f"MAVForge or an import dependency is unavailable. {install_hint}") from None

    # Independent writer: pymavlink packs the public message without a link.
    # The only payload is the fixed label BENCH and three dummy measurements.
    writer = common.MAVLink(None, srcSystem=1, srcComponent=1)
    with TemporaryDirectory(prefix="redpoint-mavforge-fixture-") as folder:
        capture = Path(folder) / "synthetic-bench.tlog"
        with capture.open("wb") as stream:
            for i, value in enumerate(SAMPLE_VALUES):
                writer.seq = i
                message = common.MAVLink_named_value_int_message(1000 * i, b"BENCH", value)
                stream.write(struct.pack(">Q", SAMPLE_UTC_US + 1_000_000 * i))
                stream.write(message.pack(writer))

        def inspect(field: str) -> tuple[dict, dict]:
            dialect = parse_dialect_string(DIALECT_XML.format(field=field), name="synthetic-bench")
            # Don't use the live CLI, a registry, or a dialect history path.
            # inspect_file opens this already-created file instead of a transport.
            inspector = Inspector(dialect, registry=None, dialect_path=None)
            kind = inspect_file(inspector, capture)
            raw = inspector.summary()
            return _summarize(kind, raw), raw

        try:
            baseline, baseline_raw = inspect("value")
            mismatch, _ = inspect("bench_reading")
        except (InspectError, KeyError, TypeError) as exc:
            raise PilotError("MAVForge returned an unreadable fixture result.") from exc

    frame_count = len(SAMPLE_VALUES)
    last_value = (baseline_raw["messages"][0].get("last") or {}).get("value")
    if (baseline != {"frames": frame_count, "decoded": frame_count,
                     "checksum_mismatches": 0, "findings": []} or last_value != SAMPLE_VALUES[-1]):
        raise PilotError("Matching definition did not decode the complete synthetic sample.")
    if mismatch != {"frames": frame_count, "decoded": 0,
                    "checksum_mismatches": frame_count, "findings": ["CRC_MISMATCH"]}:
        raise PilotError("The changed definition was not reported as a checksum mismatch.")
    return {
        "schema_version": 1,
        "status": "passed",
        "source": "built-in synthetic bench fixture",
        "mavforge_version": installed_version,
        "pymavlink_version": version("pymavlink"),
        "matching_definition": baseline,
        "different_definition": mismatch,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.parse_args(argv)
    try:
        result = run_pilot()
    except (OSError, PilotError) as exc:
        print(f"Offline MAVForge check stopped: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
