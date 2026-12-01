# YUBSUB v0.6.1 Release Candidate 1 — Spotify Beta

## Changes in RC.1

- Spotify tracks now automatically choose the highest-ranked compatible YouTube audio match with no review prompts.
- Spotify cover artwork is embedded into the exported audio, and artist/album/year/track number tags are preserved when available.
- The Spotify-specific tagging path prioritizes the original song information over mismatched YouTube metadata.
- The previous Spotify beta `yubsub-v0.6.0-rc.1` remains available, alongside stable v0.5.1.

## Purpose

An explicitly labeled **prerelease** for testing the new Spotify-link matching
workflow on normal desktop connections. It is **not** the stable or default
auto-update release. The previous **v0.5.1** remains available and unchanged.

### Quick beta test

1. Install the v0.6.1 RC for your OS on a test machine. You may overwrite
   the current desktop app, so keep the old v0.5.1 download link.
2. Paste a Spotify track share link; YUBSUB should detect it as a single track.
3. Choose MP3, click **Download Song**, and review a candidate only if YUBSUB
   can't distinguish likely duplicate recordings.
4. Verify the output decodes and plays in your DAW/audio player; listen to
   confirm the recording, title/artist/version, and playback duration.
5. Test a direct YouTube song and playlist, MP3/FLAC/WAV, cancellation,
   safe error handling, and restarting the app.
6. Report failures with the song URL, selected candidate, OS, app version,
   and error text. Never send account cookies or passwords.

### Known limitations

Spotify provides song identity, **not the downloaded audio**. YUBSUB searches
YouTube using its own yt-dlp/FFmpeg stack. The resulting audio isn't guaranteed
to be Spotify's master or equivalent quality. Downloads must be authorized.

GitHub-hosted Linux and Mac networks returned YouTube bot-check challenges:
**live Spotify metadata and matching passed, but Spotify-link audio retrieval
from those hosted runners did not**. Independently licensed direct audio
retrieval and FFmpeg playback tests passed. Actual desktop connectivity still
needs testing on a normal network before labeling the feature stable.

Until that verification, the public Render backend advertises Spotify as
unavailable by default. An explicit `YUBSUB_SPOTIFY_HOSTED_ENABLED=1` override
exists for authorized operator testing; do not enable it in production based
only on a successful metadata test.

### Test evidence

- Full findings: [LIVE_SPOTIFY_TEST_RESULTS.md](LIVE_SPOTIFY_TEST_RESULTS.md)
- Source change and CI: [PR #20](https://github.com/godthefather1952/yubsub/pull/20)

### Rollback to v0.5.1

All these releases and their original assets remain intact:

- **Mac**: https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.5.1
- **Windows**: https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.5.1
- **ChromeOS Linux**: https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.5.1

For Mac, quit YUBSUB and replace the beta app with the extracted v0.5.1
`YUBSUB.app`. For Windows, uninstall the beta in Windows Settings and install
v0.5.1 again (or use its portable ZIP). For ChromeOS Linux, download the
correct architecture-specific v0.5.1 `.deb` and reinstall/downgrade with the
Linux package manager. Save any in-progress conversions before switching.

### RC packaging and final version

The candidate packages carry internal numeric desktop version **0.6.1** to
remain compatible with Sparkle, the Windows updater, and Debian packaging.
The GitHub prerelease is labeled `yubsub-v0.6.1-rc.1` and **does not publish
signed auto-update manifests**. Stable users will not be auto-updated to RC.

To avoid in-place update ambiguity for beta testers, when desktop QA is
complete publish the next stable release with a strictly higher version
(e.g. **v0.6.1**), with official owner-signed updates and an explicit decision
about hosted Spotify support. Do not overwrite the v0.5.1 release tags.
