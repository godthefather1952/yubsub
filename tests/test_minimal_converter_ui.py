"""Regression checks for YUBSUB's compact, explanation-free converter UI."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNED_COPY = (
    "Download multiple videos as one MP3 ZIP archive.",
    "Download multiple videos as ",
    "Choose what to download",
    "Paste a YouTube link to convert audio.",
    "MP3 is best for everyday listening and sharing.",
    "FLAC files are larger.",
    "WAV exports uncompressed 16-bit PCM",
    "Higher bitrates make larger files",
    "SMALLER FILES",
    "LOSSLESS FILE",
    "16-BIT PCM",
)


def test_desktop_and_web_interface_are_the_same():
    desktop = (ROOT / "static/index.html").read_text(encoding="utf-8")
    web = (ROOT / "index.html").read_text(encoding="utf-8")
    assert desktop == web


def test_filler_copy_is_absent_including_dynamic_js():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    for text in BANNED_COPY:
        assert text not in ui, text
    for removed_element in ("modehint", "source-note", "formathint", "urlhelp"):
        assert f'id="{removed_element}"' not in ui
        assert f'el("{removed_element}")' not in ui
    assert 'aria-describedby="modehint"' not in ui


def test_format_buttons_have_no_descriptive_subtitles():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    for fmt in ("mp3", "flac", "wav"):
        assert re.search(
            rf'<input type="radio" name="format" value="{fmt}"[^>]*>'
            rf'<span><b>{fmt.upper()}</b></span></label>', ui
        )
    assert 'name="format" value="mp3" checked' in ui


def test_controls_and_download_behavior_are_preserved():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'name="mode" value="playlist" checked' in ui
    assert 'name="mode" value="single"' in ui
    assert 'name="source" value="spotify"' in ui
    assert 'el("quality-section").hidden = fmt!=="MP3"' in ui
    assert 'el("metadata").disabled=spotify' in ui
    assert 'metadata:jobSource==="spotify"||el("metadata").checked' in ui
    assert 'const fmt = selectedFormat().toUpperCase()' in ui
    assert 'el("go").disabled=NEEDS_API||(spotify&&!spotifyAvailable)' in ui
