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


def test_bitrate_slider_has_four_snap_stops_and_retains_quality_contract():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'id="bitrate-slider" min="0" max="3" step="1" value="1"' in ui
    assert 'id="bitrate-value"' not in ui
    assert 'class="bitrate-readout"' not in ui
    assert 'const BITRATE_VALUES = [128,192,256,320]' in ui
    assert 'bitrateSlider.addEventListener("input"' in ui
    assert 'button.addEventListener("click",()=>setBitrateIndex(index))' in ui
    assert 'bitrateSlider.setAttribute("aria-valuetext",quality+" kbps")' in ui
    assert 'const checked=document.querySelector(\'input[name="quality"]:checked\');' in ui
    for bitrate in ("128", "192", "256", "320"):
        assert f'data-bitrate="{bitrate}"' in ui
        assert f'name="quality" value="{bitrate}"' in ui
    assert 'name="quality" value="192" checked hidden' in ui
    assert 'class="quality-grid"' not in ui
    assert 'class="quality-option"' not in ui


def test_audio_format_uses_sliding_pill_with_subtle_yellow_glow():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'id="format-pill-group" role="radiogroup"' in ui
    assert 'class="format-selection-pill" aria-hidden="true"' in ui
    assert 'background:var(--yellow);box-shadow:0 0 16px' in ui
    assert 'transform:translateX(var(--format-position,0%))' in ui
    assert 'transition:transform .28s cubic-bezier' in ui
    assert 'const syncFormatPill = () =>' in ui
    assert 'formatPill.style.setProperty("--format-position"' in ui
    assert 'syncFormatPill();' in ui
    assert '@media(prefers-reduced-motion:reduce)' in ui
    # Actual radio inputs remain authoritative for the download format.
    for fmt in ("mp3", "flac", "wav"):
        assert f'name="format" value="{fmt}"' in ui
    assert 'format:jobFormat' in ui
