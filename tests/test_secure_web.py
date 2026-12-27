import re
import ssl
import sys
from pathlib import Path

import pytest

import secure_web

ROOT = Path(__file__).resolve().parents[1]


def test_certificates_are_found_when_the_computer_offers_none(monkeypatch, tmp_path):
    """A packaged Mac app looks for certificates in a folder that does not exist."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "none.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "none"))
    if sys.platform != "win32":     # Windows always offers its own list.
        assert not ssl.create_default_context().get_ca_certs()
    context = secure_web.context()
    assert len(context.get_ca_certs()) > 50
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


@pytest.mark.parametrize("name", ["trial.py", "spotify_online_provider.py", "local_audio_provider.py"])
def test_every_web_request_uses_them(name):
    calls = re.findall(r"\burlopen\(.*", (ROOT / name).read_text(encoding="utf-8"))
    assert calls and all("context=secure_web.context()" in call for call in calls)
