"""Every open checks for a signed update, and an outdated copy must install it."""
import base64
import hashlib
import io
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
for folder in ("windows-app", "chromeos-app", "mac-app"):
    sys.path.insert(0, str(ROOT / folder))
import chromeos_app
import linux_updater
import sign_release as mac_signing
import sparkle_updater
import win_updater

INSTALLER = b"pretend installer " * 1000


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """An installed 0.10.0 app and a properly signed 0.11.0 release."""
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    (tmp_path / "windows-app").mkdir()
    (tmp_path / "windows-app" / "VERSION").write_text("0.10.0\n")
    (tmp_path / "update-public-key.txt").write_text(base64.b64encode(public).decode())
    program = tmp_path / "program"
    program.mkdir()
    (program / "unins000.exe").write_bytes(b"")
    name = "YUBSUB-Setup-v0.11.0.exe"
    raw = json.dumps({"version": "0.11.0", "installer": name, "size": len(INSTALLER),
                      "sha256": hashlib.sha256(INSTALLER).hexdigest()}).encode()
    prefix = "https://github.com/godthefather1952/yubsub/releases/download/windows-v0.11.0/"
    signature = base64.b64encode(key.sign(win_updater.CONTEXT + raw))
    files = {prefix + "windows-update.json": raw, prefix + "windows-update.sig": signature,
             prefix + name: INSTALLER}
    files[win_updater.RELEASES_API] = json.dumps([{
        "tag_name": "windows-v0.11.0", "draft": False, "prerelease": False,
        "assets": [{"name": url.rsplit("/", 1)[1], "browser_download_url": url}
                   for url in files]}]).encode()

    class Response(io.BytesIO):
        def geturl(self):
            return "https://objects.githubusercontent.com/file"

    started = []
    monkeypatch.setattr(win_updater, "_open", lambda url, accept="": Response(files[url]))
    monkeypatch.setattr(win_updater, "resources_dir", lambda: tmp_path)
    monkeypatch.setattr(win_updater.sys, "executable", str(program / "YUBSUB.exe"))
    monkeypatch.setattr(win_updater.subprocess, "Popen",
                        lambda args, **options: started.append((args, options)))
    monkeypatch.setattr(win_updater, "_close_window", lambda: None)
    win_updater._progress.clear()
    win_updater._progress.update(state="idle", percent=0)
    return SimpleNamespace(files=files, started=started, program=program, installer=prefix + name,
                           version=tmp_path / "windows-app" / "VERSION")


def finish_update():
    for thread in threading.enumerate():
        if thread.name == "yubsub-update":
            thread.join(10)


def test_windows_installs_and_relaunches_without_questions(windows, monkeypatch):
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "old version")
    found = win_updater.check_for_update()
    assert (found["update_available"], found["current"], found["version"], found["portable"]) == (
        True, "0.10.0", "0.11.0", False)
    assert win_updater.start_update() == {"ok": True}
    finish_update()
    assert win_updater.update_progress() == {"state": "installing", "percent": 100}
    (args, options), = windows.started
    assert Path(args[0]).read_bytes() == INSTALLER
    assert {"/SILENT", "/RELAUNCH=1", "/NORESTARTAPPLICATIONS"} <= set(args)
    assert "_PYI_ARCHIVE_FILE" not in options["env"]
    script = (ROOT / "windows-app" / "installer.iss").read_text()
    assert "Check: RelaunchAfterUpdate" in script and "{param:RELAUNCH|0}" in script


def test_windows_never_runs_a_tampered_installer(windows):
    windows.files[windows.installer] = INSTALLER[:-1] + b"!"
    win_updater.start_update()
    finish_update()
    assert win_updater.update_progress()["state"] == "error"
    assert windows.started == []
    # The person can try again once the download is good.
    windows.files[windows.installer] = INSTALLER
    win_updater.start_update()
    finish_update()
    assert len(windows.started) == 1


def test_windows_current_offline_and_portable_copies(windows, monkeypatch):
    windows.version.write_text("0.11.0")
    assert win_updater.check_for_update() == {
        "ok": True, "update_available": False, "current": "0.11.0"}
    windows.version.write_text("0.10.0")
    (windows.program / "unins000.exe").unlink()
    assert win_updater.check_for_update()["portable"] is True
    assert win_updater.start_update() == {"ok": True}
    finish_update()
    assert len(windows.started) == 1

    def offline(*_):
        raise OSError("no network")
    monkeypatch.setattr(win_updater, "_open", offline)
    result = win_updater.check_for_update()
    assert result["ok"] is False and "update_available" not in result


def test_update_screen_never_offers_a_github_download():
    ui = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    gate = ui[ui.index('<div id="update-gate"'):ui.index('<div id="page">')]
    script = ui[ui.index("// Required updates."):ui.index("// WKWebView treats audio")]
    assert "github" not in (gate + script).lower()


def test_mac_feed_marks_every_release_required(tmp_path):
    for arch in mac_signing.ARCHES:
        (tmp_path / f"YUBSUB-macOS-{arch}.zip").write_bytes(b"z" * 200)
    for feed in mac_signing.sign_archives(tmp_path, "0.11.0", Ed25519PrivateKey.generate()):
        item = ET.parse(feed).find("channel/item")
        assert item.find("{" + mac_signing.SPARKLE + "}criticalUpdate") is not None
    script = (ROOT / "mac-app" / "build_macos.sh").read_text()
    assert "SUEnableAutomaticChecks bool false" in script


def test_mac_uses_the_first_answer_sparkle_gives(monkeypatch):
    info = SimpleNamespace(objectForInfoDictionaryKey_=lambda key: "0.10.0")
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSBundle=SimpleNamespace(mainBundle=lambda: info)))
    assert sparkle_updater.check_for_update()["ok"] is False
    monkeypatch.setattr(sparkle_updater, "_controller", object())

    def answer_with(*answers):
        monkeypatch.setattr(sparkle_updater, "_when_idle",
                            lambda action: [sparkle_updater._record(a) for a in answers])

    answer_with({"ok": True, "update_available": True, "version": "0.11.0"}, {"ok": False})
    found = sparkle_updater.check_for_update()
    assert (found["version"], found["current"], found["method"]) == ("0.11.0", "0.10.0", "sparkle")
    answer_with({"ok": True, "update_available": False}, {"ok": False})
    assert sparkle_updater.check_for_update()["update_available"] is False
    answer_with()
    monkeypatch.setattr(sparkle_updater, "CHECK_SECONDS", 0.01)
    assert sparkle_updater.check_for_update()["ok"] is False


def test_mac_run_from_downloads_is_still_told_to_update(monkeypatch, tmp_path):
    for arch in mac_signing.ARCHES:
        (tmp_path / f"YUBSUB-macOS-{arch}.zip").write_bytes(b"z" * 200)
    feed = mac_signing.sign_archives(tmp_path, "0.11.0", Ed25519PrivateKey.generate())[0]
    plist = {"CFBundleShortVersionString": "0.10.0", "CFBundleVersion": "1000", "SUFeedURL": "x"}
    data = [feed.read_bytes()]
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSBundle=SimpleNamespace(mainBundle=lambda: SimpleNamespace(
            objectForInfoDictionaryKey_=plist.get)),
        NSURL=SimpleNamespace(URLWithString_=lambda url: url),
        NSData=SimpleNamespace(dataWithContentsOfURL_=lambda url: data[0])))
    monkeypatch.setattr(sparkle_updater, "_controller", object())
    monkeypatch.setattr(sparkle_updater, "_when_idle", lambda action: sparkle_updater._record(
        {"ok": False, "error": "x", "misplaced": True}))
    found = sparkle_updater.check_for_update()
    assert (found["update_available"], found["version"], found["misplaced"]) == (True, "0.11.0", True)
    plist["CFBundleVersion"] = "1100"
    assert sparkle_updater.check_for_update()["update_available"] is False
    data[0] = None  # Offline.
    assert sparkle_updater.check_for_update()["ok"] is False


def test_linux_new_version_can_replace_the_old_process(monkeypatch):
    from flask import Flask
    backend = SimpleNamespace(app=Flask("yubsub-quit-test"), LOCK=threading.RLock(),
                              JOBS={}, FINAL={"complete", "cancelled", "error"})
    monkeypatch.setattr(chromeos_app, "_backend", lambda: backend)
    chromeos_app.register_routes()
    stopped = threading.Event()
    monkeypatch.setattr(chromeos_app, "running_server", SimpleNamespace(shutdown=stopped.set))
    client = backend.app.test_client()
    quit_url = "/api/chromeos/quit"
    assert client.post(quit_url, headers={"Origin": "https://evil.test"}).status_code == 403
    backend.JOBS["a"] = {"status": "downloading"}
    assert client.post(quit_url).status_code == 409
    assert not stopped.is_set()
    backend.JOBS.clear()
    assert client.post(quit_url).status_code == 200
    assert stopped.wait(2)


def test_linux_process_keeps_reporting_its_own_version(monkeypatch, tmp_path):
    (tmp_path / "chromeos-app").mkdir()
    version = tmp_path / "chromeos-app" / "VERSION"
    version.write_text("0.10.0")
    monkeypatch.setattr(linux_updater, "resources_dir", lambda: tmp_path)
    monkeypatch.setattr(linux_updater, "_running_version", None)
    linux_updater.pin_running_version()
    version.write_text("0.11.0")  # The .deb was installed while YUBSUB stayed open.
    assert linux_updater.current_version() == "0.10.0"
    assert linux_updater.installed_version() == "0.11.0"
