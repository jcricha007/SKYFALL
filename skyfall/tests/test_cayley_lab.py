import http.client
import json
from pathlib import Path
import shutil
from urllib.parse import urlsplit

import pytest

from skyfall import cayley_lab


def request(lab, route="", method="GET", host=None):
    parsed = urlsplit(lab.url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
    headers = {} if host is None else {"Host": host}
    connection.request(method, parsed.path + route, headers=headers)
    response = connection.getresponse()
    data = response.read()
    result = response.status, dict(response.getheaders()), data
    connection.close()
    return result


def test_complete_source_and_licenses():
    result = cayley_lab.verify_snapshot()
    paths = {row["path"] for row in result["files"]}
    assert len(paths) == 51
    assert {"LICENSE", "vendor/LICENSE-three.txt", "docs/hero.jpg", ".nojekyll",
            "js/main.js", "test/validate.mjs", "tools/record.mjs"} <= paths
    assert len([p for p in paths if p.startswith("js/aircraft/") and p != "js/aircraft/index.js"]) == 9


def test_identity_mismatch_is_fatal(tmp_path):
    source = tmp_path / "source"
    shutil.copytree(cayley_lab.SOURCE, source)
    (source / "js/main.js").write_text("changed")
    with pytest.raises(ValueError, match="identity mismatch"):
        cayley_lab.CayleyLab(source=source)


@pytest.mark.parametrize("path", ["../escape", "/absolute", "js/../escape", "a\\b", ""])
def test_manifest_rejects_unsafe_paths(tmp_path, path):
    source = tmp_path / "source"
    shutil.copytree(cayley_lab.SOURCE, source)
    manifest = json.loads((source / "SNAPSHOT.json").read_text())
    manifest["files"][0]["path"] = path
    (source / "SNAPSHOT.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="manifest identity"):
        cayley_lab.verify_snapshot(source)


def test_server_routes_and_byte_identity():
    with cayley_lab.CayleyLab() as lab:
        assert lab.server.server_address[0] == "127.0.0.1"
        status, headers, content = request(lab)
        assert status == 200 and b"Cayley reference lab" in content
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert "https://" not in headers["Content-Security-Policy"]
        assert "geolocation=()" in headers["Permissions-Policy"]
        assert b'src="skyfall.png"' in content
        status, headers, content = request(lab, "skyfall.png")
        assert status == 200 and headers["Content-Type"] == "image/png"
        assert content == (cayley_lab.RESOURCES.parent / "branding/skyfall.png").read_bytes()
        status, headers, content = request(lab, "cayley/js/main.js")
        assert status == 200 and content == (cayley_lab.SOURCE / "js/main.js").read_bytes()
        assert headers["Content-Type"] == "text/javascript"
        status, headers, content = request(lab, "cayley/docs/hero.jpg", "HEAD")
        assert status == 200 and content == b"" and int(headers["Content-Length"]) == 326659
        _, _, content = request(lab, "session.json")
        assert json.loads(content)["physics_authority"] == "cayley-reference-only"
        assert lab.start() == lab.url  # repeated opening reuses the same owned server
    assert lab.server is None and lab.thread is None
    lab.close()


@pytest.mark.parametrize("route", ["../", "cayley/", "cayley/../../cli.py",
    "cayley/%2e%2e/%2e%2e/cli.py", "cayley/SNAPSHOT.json", "not-listed", "cayley/js%5cmain.js"])
def test_no_directory_listing_or_arbitrary_files(route):
    with cayley_lab.CayleyLab() as lab:
        assert request(lab, route)[0] == 404


def test_host_rebinding_wrong_capability_and_writes_rejected():
    with cayley_lab.CayleyLab() as lab:
        assert request(lab, host="attacker.example")[0] == 403
        assert request(lab, method="POST")[0] == 501
        parsed = urlsplit(lab.url)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port)
        conn.request("GET", "/wrong-capability/cayley/index.html")
        assert conn.getresponse().status == 404
        conn.close()


def test_network_policies_are_bounded_and_explicit():
    assert "https://" not in cayley_lab.content_policy("offline")
    scenery = cayley_lab.content_policy("scenery")
    assert "https://tiles.maps.eox.at" in scenery
    assert "api.open-meteo.com" not in scenery
    assert "api.open-meteo.com" in cayley_lab.content_policy("live-weather")
    for mode in cayley_lab.NETWORK_MODES:
        policy = cayley_lab.content_policy(mode)
        assert "unsafe-eval" not in policy and "https: " not in policy
    with pytest.raises(ValueError):
        cayley_lab.CayleyLab("arbitrary")


def test_cli_verification_never_opens_browser(monkeypatch, capsys):
    monkeypatch.setattr(cayley_lab.webbrowser, "open", lambda _: pytest.fail("browser opened"))
    assert cayley_lab.main(["--verify"]) == 0
    assert json.loads(capsys.readouterr().out)["verified_files"] == 51


def test_ui_reuses_and_closes_lab(monkeypatch):
    from skyfall import cayley_ui
    opened = []
    monkeypatch.setattr(cayley_ui.webbrowser, "open", lambda url: opened.append(url) or True)
    control = cayley_ui.CayleyController(None)
    control.open(); control.open()
    assert opened[0] == opened[1]
    assert control.lab.network == "offline"
    control.close(); control.close()
    assert control.lab is None


def test_ui_browser_unavailable_keeps_manual_url(monkeypatch):
    from skyfall import cayley_ui
    messages = []
    monkeypatch.setattr(cayley_ui.webbrowser, "open", lambda _: False)
    monkeypatch.setattr(cayley_ui.messagebox, "showinfo", lambda *a, **k: messages.append(a))
    control = cayley_ui.CayleyController(None)
    try:
        control.open()
        assert control.lab.url in messages[0][1]
    finally:
        control.close()
