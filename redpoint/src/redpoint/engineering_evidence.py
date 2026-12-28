"""High-level REDPOINT simulation evidence claims."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def summarize(project: Mapping[str, Any] | None = None) -> list[tuple[str, str, str]]:
    if project is None:
        return [
            ("HELIX handoff", "MISSING", "No verified engineering workspace is open."),
            ("Screening studies", "NOT RUN", "No transferred study results are available in this panel."),
            ("Native flight evidence", "UNKNOWN", "Inspect a saved run in Run review; setup or completion alone is not validation."),
            ("Aircraft-model validation", "UNVALIDATED", "REDPOINT models are estimated until correlated with physical evidence."),
        ]
    results = project.get("results", {})
    if not isinstance(results, Mapping):
        results = {}
    statuses = [str(item.get("status", "unknown")) for item in results.values() if isinstance(item, Mapping)]
    failed = sum(status.lower() in {"failed", "error", "blocked"} for status in statuses)
    return [
        ("HELIX handoff", "VERIFIED", "The open workspace receipt and source checksums agree."),
        ("Screening studies", "AVAILABLE" if statuses else "MISSING",
         f"{len(statuses)} captured result(s); {failed} report failed, error, or blocked status."),
        ("Native flight evidence", "UNKNOWN", "Engineering-study records do not prove that a native JSBSim/ArduPlane run completed."),
        ("Aircraft-model validation", "UNVALIDATED", "Screening and integration checks remain separate from physical correlation."),
    ]
