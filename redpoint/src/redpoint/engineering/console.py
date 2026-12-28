"""Console helpers shared by the Project PRISM command-line tools."""

from __future__ import annotations

import sys


def print_report(text: str) -> None:
    """Print report text without failing on a legacy console code page.

    The reports use degree signs, superscripts, and box-drawing characters. A
    Windows console still defaults to cp1252, which cannot encode them, so the
    stream is reconfigured to UTF-8 where the platform allows it and otherwise
    falls back to replacing only the characters the console cannot show. Report
    files are always written as UTF-8 and keep every character.
    """

    stream = sys.stdout
    try:
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, OSError, ValueError):
        pass
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        print(text.encode(encoding, errors="replace").decode(encoding))

