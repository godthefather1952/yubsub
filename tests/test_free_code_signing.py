"""Regression checks for the proposed free-signing release contract."""
from pathlib import Path
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[1]

def read(path):
    return (ROOT / path).read_text(encoding="utf-8")

def test_version_resource_matches_project():
    generate = runpy.run_path(str(ROOT / "windows-app/make_version_info.py"))["version_resource"]
    version = read("windows-app/VERSION").strip()
    resource = generate(version)
    compile(resource, "<version-resource>", "eval")
    assert "StringStruct('CompanyName', '2.wav')" in resource
    assert "StringStruct('ProductName', 'YUBSUB')" in resource
    assert f"StringStruct('ProductVersion', {version!r})" in resource
    for invalid in ("", "1.2", "1.2.65536", "1.2.3-beta"):
        with pytest.raises(ValueError):
            generate(invalid)

def test_release_signing_order():
    workflow = read(".github/workflows/windows-app.yml")
    steps = [
        "Require reviewed production signing configuration",
        "Upload only the first-party unsigned executable",
        "Submit YUBSUB executable to SignPath",
        "Verify signed executable and replace before packaging",
        "Package self-contained portable EXE and Windows installer",
        "Upload unsigned installer containing the signed YUBSUB executable",
        "Submit YUBSUB installer to SignPath",
        "Verify installer signature and final release payloads",
        "Upload Windows executable and installer",
        "Verify release credentials and sign Windows update manifest",
        "Publish Windows assets",
    ]
    positions = [workflow.index(step) for step in steps]
    assert positions == sorted(positions)
    assert "SIGNPATH_RELEASE_READY" in workflow
    assert "secrets.SIGNPATH_API_TOKEN" in workflow
    assert "path: dist/YUBSUB/YUBSUB.exe" in workflow
    assert "SPARKLE_PRIVATE_KEY" in workflow
    assert "TimeStamperCertificate" in read("windows-app/verify_authenticode.ps1")
    assert "SignPath Foundation" in read("windows-app/verify_authenticode.ps1")

def test_license_bundled_and_macos_verification_preserved():
    assert "GNU GENERAL PUBLIC LICENSE" in read("LICENSE")
    assert "Version 3, 29 June 2007" in read("LICENSE")
    assert "GPL-3.0-only" in read("README.md")
    assert "YUBSUB-GPL-3.0.txt" in read("windows-app/build_windows.ps1")
    assert "YUBSUB-GPL-3.0.txt" in read("mac-app/build_macos.sh")
    assert "'LICENSE:licenses'" in read("chromeos-app/build_linux.sh")
    assert "codesign --verify --deep --strict" in read("mac-app/build_macos.sh")
