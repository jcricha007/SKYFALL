"""Owned, loopback-only host for the unchanged Cayley reference simulator.

This mode never drives JSBSim, ArduPlane or Unreal. Network access is off unless
the person launching the lab explicitly selects a provider mode.
"""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import secrets
import threading
from urllib.parse import unquote, urlsplit
import webbrowser

SOURCE = Path(__file__).parent / "_vendor" / "cayley"
RESOURCES = Path(__file__).parent / "resources" / "cayley"
COMMIT = "2d52a5b76208c19d9dcd18ac1a3f954e859f6948"
MANIFEST_SHA256 = "76c4d567913904c2341da6e4e3f2689867497b8b062ab88a6585b9978b09d329"
NETWORK_MODES = ("offline", "scenery", "live-weather")
SCENERY_ORIGINS = (
    "https://tiles.maps.eox.at", "https://s3.amazonaws.com/elevation-tiles-prod/",
    "https://tiles.openfreemap.org", "https://davidmegginson.github.io/ourairports-data/",
)


def verify_snapshot(source=SOURCE):
    """Verify the complete original snapshot, including binary and dot files."""
    source = Path(source)
    raw = (source / "SNAPSHOT.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("Cayley source snapshot manifest identity mismatch")
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1 or manifest.get("commit") != COMMIT:
        raise ValueError("Unknown Cayley source snapshot")
    entries = manifest.get("files")
    if not isinstance(entries, list) or len(entries) != 51:
        raise ValueError("Incomplete Cayley source manifest")
    seen = set()
    for entry in entries:
        name = entry["path"]
        if (not isinstance(name, str) or name in seen or "\\" in name or
                any(p in ("", ".", "..") for p in name.split("/")) or name.startswith("/")):
            raise ValueError("Invalid Cayley source path")
        seen.add(name)
        path = source / name
        if path.is_symlink() or source.resolve() not in path.resolve().parents:
            raise ValueError("Cayley source must stay inside the snapshot")
        data = path.read_bytes()
        blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if (len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]
                or blob != entry["git_blob_sha1"]):
            raise ValueError(f"Cayley source identity mismatch: {name}")
    return manifest


def content_policy(mode):
    if mode not in NETWORK_MODES:
        raise ValueError("Unknown Cayley network mode")
    origins = list(SCENERY_ORIGINS) if mode != "offline" else []
    if mode == "live-weather":
        origins.append("https://api.open-meteo.com")
    remote = " ".join(origins)
    return ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"connect-src 'self' {remote}; img-src 'self' data: blob: {remote}; "
            "worker-src 'self' blob:; media-src 'self' blob:; frame-src 'self'; "
            "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'self'")


class CayleyLab:
    """A read-only file whitelist, ephemeral URL and bounded server lifetime."""
    def __init__(self, network="offline", *, source=SOURCE, resources=RESOURCES):
        self.policy = content_policy(network)
        self.network = network
        self.source, self.resources = Path(source), Path(resources)
        self.manifest = verify_snapshot(source)
        self.files = {entry["path"] for entry in self.manifest["files"]}
        self.token = secrets.token_urlsafe(24)
        self.server = None
        self.thread = None

    @property
    def url(self):
        if self.server is None:
            raise RuntimeError("Cayley lab is not running")
        return f"http://127.0.0.1:{self.server.server_port}/{self.token}/"

    def start(self):
        if self.server is not None:
            return self.url
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # Do not journal the ephemeral capability URL.

            def do_GET(self):
                self._respond(False)

            def do_HEAD(self):
                self._respond(True)

            def _respond(self, head):
                expected = f"127.0.0.1:{self.server.server_port}"
                if self.headers.get("Host") != expected:
                    self.send_error(403, "Loopback host required")
                    return
                request = urlsplit(self.path)
                route = unquote(request.path)
                prefix = "/" + owner.token + "/"
                if request.scheme or request.netloc or not route.startswith(prefix):
                    self.send_error(404)
                    return
                name = route[len(prefix):]
                if name == "session.json":
                    data = json.dumps({"schema_version": 1, "network": owner.network,
                                       "source_commit": COMMIT,
                                       "physics_authority": "cayley-reference-only"}).encode()
                    media = "application/json"
                elif name == "skyfall.png":
                    from .branding import LOGO
                    if LOGO.is_symlink() or not LOGO.is_file():
                        self.send_error(404)
                        return
                    data = LOGO.read_bytes()
                    media = "image/png"
                elif name in ("", "host.js", "host.css", "bridge.js"):
                    path = owner.resources / (name or "index.html")
                    data = path.read_bytes()
                    media = {"": "text/html", "host.js": "text/javascript", "host.css": "text/css", "bridge.js": "text/javascript"}[name]
                elif name.startswith("cayley/") and name[7:] in owner.files:
                    path = owner.source / name[7:]
                    if path.is_symlink() or owner.source.resolve() not in path.resolve().parents:
                        self.send_error(404)
                        return
                    data = path.read_bytes()
                    media = "text/javascript" if path.suffix in (".js", ".mjs") else (
                        mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", media)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Security-Policy", owner.policy)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=()")
                self.end_headers()
                if not head:
                    self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True,
                                       name="skyfall-cayley-lab")
        self.thread.start()
        return self.url

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)
            self.server = self.thread = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="SKYFALL Cayley reference lab (separate physics)")
    parser.add_argument("--network", choices=NETWORK_MODES, default="offline",
                        help="scenery enables declared map providers; live-weather also enables the non-commercial Open-Meteo API")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--verify", action="store_true", help="Verify all source hashes without starting a server")
    args = parser.parse_args(argv)
    if args.verify:
        manifest = verify_snapshot()
        print(json.dumps({"commit": manifest["commit"], "verified_files": len(manifest["files"])}))
        return 0
    if args.network != "offline":
        print("Online mode shares selected locations and your IP with declared map providers; see docs/CAYLEY_LAB.md.")
    if args.network == "live-weather":
        print("Open-Meteo free API: non-commercial use only. Ensure your use is permitted before proceeding.")
    with CayleyLab(args.network) as lab:
        print(lab.url, flush=True)
        if not args.no_browser:
            webbrowser.open(lab.url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
