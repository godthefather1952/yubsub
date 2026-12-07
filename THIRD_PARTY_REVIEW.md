# Third-party licensing and release compliance review

Status: preliminary inventory; production release compliance is not yet established.

YUBSUB-owned code is intended to be licensed GPL-3.0-only. Existing third-party code and assets retain their respective licenses. Do not relicense upstream code or imply endorsement. Audit contributor ownership and artwork/fonts before merging.

Observed from requirements.txt and the platform build scripts:

| Component | Preliminary concern |
| --- | --- |
| Flask, Gunicorn, Mutagen, yt-dlp and yt-dlp extras | Resolve exact installed versions, transitive licenses, notices and applicable corresponding-source obligations (Mutagen is GPL). |
| Python, PyInstaller, pywebview, Pillow, cryptography | Verify exact versions, PyInstaller bootloader exception, runtime libraries and distribution notices. |
| Deno 2.9.7 | Preserve license and bundled third-party notices; verify exact upstream release. |
| FFmpeg/FFprobe | Windows uses a moving Gyan essentials archive; macOS downloads ffmpeg-static 6.1.1 binaries. Record exact upstream versions, hashes, configuration flags, patches and complete corresponding source; license text alone is insufficient. Verify FFprobe independently. |
| Sparkle 2.10.1 | Preserve upstream notices; verify exact bundle and dependencies. |
| Microsoft WebView2 bootstrapper | Proprietary Microsoft-signed redistributable in Windows installer. Verify redistribution terms and obtain SignPath eligibility confirmation or remove from signed installer. |
| Inno Setup | Verify compiler/runtime license and redistribution terms; coordinate signed uninstaller configuration with SignPath. |
| ChromeOS system FFmpeg and other system dependencies | Document external package dependencies separately. |

Required before production distribution: record resolved versions and SHA-256 values; generate an SBOM and complete notices; provide corresponding source/build scripts for GPL-covered binaries and applicable dependencies alongside each release; verify all licenses and third-party assets; eliminate unapproved proprietary components from the signing scope. No commercial dual-licensing under the free Foundation policy. Do not claim this inventory is a completed legal audit.

The current build installs floating dependencies and nightly yt-dlp and retrieves a moving FFmpeg archive. Pin and verify exact inputs before production signing. Keep private update/signing keys out of source and artifacts.
