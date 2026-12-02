"""Hide background audio tools on Windows without changing stdout/stderr.

PyInstaller --windowed only hides YUBSUB itself; FFmpeg/ffprobe/Deno are
console-subsystem child processes and need CREATE_NO_WINDOW at launch.
"""
import os
import subprocess


def background_audio_process_options(is_windows=None):
    if is_windows is None:
        is_windows = os.name == "nt"
    if not is_windows:
        return {}
    options = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    # yt-dlp already supplies STARTF_USESHOWWINDOW for its own utilities.
    # Our directly spawned FFmpeg/Deno/FFprobe processes get both hints.
    startup_factory = getattr(subprocess, "STARTUPINFO", None)
    if startup_factory is not None:
        startupinfo = startup_factory()
        startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        options["startupinfo"] = startupinfo
    return options
