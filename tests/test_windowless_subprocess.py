"""Windows subprocess tests: audio tools must not open visible CMD windows."""
import subprocess

import music_metadata
import spotify_source
from windowless_subprocess import background_audio_process_options

NO_WINDOW = 0x08000000


def test_windows_background_audio_options_are_cross_platform():
    assert background_audio_process_options(is_windows=True)["creationflags"] & NO_WINDOW
    assert background_audio_process_options(is_windows=False) == {}


def test_spotify_ffmpeg_transcode_runs_without_console_window(monkeypatch, tmp_path):
    source = tmp_path / "audio.source"
    target = tmp_path / "export.mp3"
    source.write_bytes(b"AUDIO")
    calls = []
    monkeypatch.setattr(spotify_source, "background_audio_process_options",
                        lambda: {"creationflags": NO_WINDOW})
    def run(command, **kwargs):
        calls.append((command, kwargs))
        assert kwargs["creationflags"] & NO_WINDOW
        assert kwargs["capture_output"] is True
        assert kwargs["check"] is True
        target.write_bytes(b"ENCODED")
    monkeypatch.setattr(spotify_source.subprocess, "run", run)
    spotify_source.transcode(source, target, "mp3", 192)
    assert target.read_bytes() == b"ENCODED"
    assert calls[0][0][0] == "ffmpeg"


def test_webp_album_cover_converter_runs_without_console(monkeypatch):
    monkeypatch.setattr(music_metadata, "background_audio_process_options",
                        lambda: {"creationflags": NO_WINDOW})
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        assert kwargs["creationflags"] & NO_WINDOW
        assert kwargs["capture_output"] is True
        return subprocess.CompletedProcess(command, 0, b"\xff\xd8\xffTEST_JPEG", b"")
    monkeypatch.setattr(music_metadata.subprocess, "run", run)
    data = b"RIFF" + b"\x14\x00\x00\x00" + b"WEBP" + b"dummy-content"
    output = music_metadata._image_type(data)
    assert output == ("image/jpeg", b"\xff\xd8\xffTEST_JPEG")
    assert calls[0][0][0] == "ffmpeg"
