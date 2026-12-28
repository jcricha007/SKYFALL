"""Validate pinned source, allowing only Git's LF-to-CRLF checkout conversion."""
import hashlib
import json
from pathlib import Path
from .scenario import VENDOR


def git_blob_sha(content):
    return hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()


def verify_snapshot(root=VENDOR):
    root = Path(root)
    manifest = json.loads((root / "SNAPSHOT.json").read_text(encoding="utf-8"))
    for item in manifest["files"]:
        content = (root / item["vendored_path"]).read_bytes()
        expected = item["git_blob_sha"]
        if git_blob_sha(content) == expected:
            continue
        # Existing Windows clones may already contain CRLF before .gitattributes
        # was added. Match the original LF blob; never rewrite the snapshot.
        if git_blob_sha(content.replace(b"\r\n", b"\n")) != expected:
            raise ValueError(f"Pinned source snapshot changed: {item['vendored_path']}")
    return manifest
