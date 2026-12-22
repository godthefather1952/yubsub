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
    assert 'transition:transform .45s cubic-bezier(.65,0,.35,1)' in ui
    assert 'const syncFormatPill = () =>' in ui
    assert 'formatPill.style.setProperty("--format-position"' in ui
    assert 'syncFormatPill();' in ui
    assert '@media(prefers-reduced-motion:reduce)' in ui
    # Actual radio inputs remain authoritative for the download format.
    for fmt in ("mp3", "flac", "wav"):
        assert f'name="format" value="{fmt}"' in ui
    assert 'format:jobFormat' in ui


def test_bitrate_visual_thumb_and_fill_share_animated_position():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'class="bitrate-track" aria-hidden="true"' in ui
    assert 'class="bitrate-fill"' in ui
    assert 'class="bitrate-thumb"' in ui
    assert 'width:calc(var(--bitrate-progress) + 29px)' in ui
    assert 'left:var(--bitrate-progress)' in ui
    assert 'transition:width var(--bitrate-motion) cubic-bezier(.65,0,.35,1)' in ui
    assert 'transition:left var(--bitrate-motion) cubic-bezier(.65,0,.35,1)' in ui
    assert 'bitrateSlider.parentElement.style.setProperty("--bitrate-progress"' in ui
    assert '#bitrate-slider:focus-visible+.bitrate-track .bitrate-thumb' in ui
    assert 'transition:none!important' in ui


def test_playlist_preview_browses_four_tracks_without_truncating_playlist():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'PREVIEW_ROWS=4' in ui
    assert 'previewTracks.slice(previewStart,previewStart+PREVIEW_ROWS)' in ui
    assert 'previewTracks=preview.tracks' in ui
    assert 'id="preview-up"' in ui and 'id="preview-down"' in ui
    assert 'class="preview-scrub-thumb"' in ui
    assert 'previewRail.hidden=!overflow' in ui


def test_headline_is_top_aligned_and_sticky_on_desktop():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'class="headline-panel" aria-labelledby="headline"' in ui
    assert re.search(r'\.main\{[^}]*align-items:start', ui)
    assert '.headline-panel{position:sticky;' in ui
    assert '@media(min-width:761px) and (min-height:520px)' in ui


def test_requested_intro_waveform_and_footer_copy_are_removed():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    for removed in ('Your favorite collection, without the chaos', 'class="art"', 'class="legal"'):
        assert removed not in ui
    assert 'class="footerlogo"' in ui


def test_background_dots_ease_toward_pointer_without_blocking_controls():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert '<canvas id="dot-field" aria-hidden="true"></canvas>' in ui
    assert '#dot-field{position:fixed;inset:0;z-index:-1;' in ui
    assert 'height:100%;pointer-events:none}' in ui
    assert 'const CATCH_UP=2.1;' in ui
    # Over the converter card, the round glow grows just past its sides.
    assert 'size=box.width/2+SPILL;' in ui
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in ui
    assert 'document.addEventListener("visibilitychange",sync)' in ui


def test_page_ends_bounce_softly_without_moving_the_background():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert ui.index('id="dot-field"') < ui.index('<div id="page">') < ui.index('<div class="container">')
    assert 'root.style.overscrollBehaviorY="none";' in ui
    assert 'if(calm.matches)return;' in ui
    assert 'page.style.transform="";return;' in ui


def test_download_arcade_only_runs_during_conversions_and_uses_the_dot_grid():
    ui = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert '<canvas id="arcade" aria-hidden="true" hidden></canvas>' in ui
    assert '#arcade{position:fixed;inset:0;z-index:20;width:100%;height:100%;pointer-events:none}' in ui
    # Both canvases share one grid, so the background dots become the court.
    assert 'const GAP=24, RADIUS=190' in ui and 'const GAP=24;  ' in ui
    assert 'const converting=()=>!el("results").hidden&&!el("cancel").hidden;' in ui
    assert 'event.target.closest(".workspace")' in ui
    assert 'direction[0]?"pong":"snake"' in ui


def test_page_stays_readable_with_the_windows_default_encoding():
    # Windows runners read text as cp1252 unless told otherwise.
    (ROOT / "static/index.html").read_bytes().decode("cp1252")
