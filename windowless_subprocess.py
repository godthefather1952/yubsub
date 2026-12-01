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
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
