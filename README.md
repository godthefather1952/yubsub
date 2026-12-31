# YUBSUB — Playlist in. Audio out.

## Official YUBSUB v0.11.5

**Stable:** YouTube video/playlist conversion, SoundCloud tracks and sets, and
Spotify song, album and playlist matching. The verified MP3/FLAC/WAV conversion engine, automatic matching,
per-track metadata and artwork, ZIP playlists and signed update channels remain.
Spotify supplies metadata only; audio is retrieved from independently accessible
recordings that users are authorized to save.

- [macOS — Intel and Apple Silicon](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.11.5)
- [Windows x64](https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.11.5)
- [Linux (Debian/Ubuntu) and ChromeOS](https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.11.5)

**New in v0.11.5:** A short, silent startup animation. Click or press any key to skip it.

**Introduced in v0.11.4:** Subscriptions are open again, now through Whop. Existing Gumroad keys keep working, and the free trial stays at 35 songs.

**Introduced in v0.11.3:** A free trial of 35 songs instead of 25.

**Introduced in v0.11.2:** Clearer message when someone enters an old Payhip key.

**Fixed in v0.11.1:** Spotify links failing on some Macs.

**Introduced in v0.11.0:** 25 free songs, then $5.99 a month or $25.99 a year. Failed and cancelled songs don't count.

**Introduced in v0.10.0:** YUBSUB checks for updates every time it opens, and an outdated copy must update before it can be used. Offline copies still open.

[All releases](https://github.com/godthefather1952/yubsub/releases)

## YUBSUB desktop app — ChromeOS Linux

The ChromeOS edition installs as a Debian Linux application on supported
Chromebooks. It offers the shared local MP3/FLAC downloader, single/playlist
conversion, metadata/artwork, browser-native clipboard and saving, and verified
required updates. Builds use native amd64 and arm64 GitHub runners and
produce two .deb packages. ChromeOS Linux support is required; the PWA and
Chrome extension versions are not part of this implementation.

See [ChromeOS installation and build documentation](chromeos-app/README.md).
Official releases use separate chromeos-vX.Y.Z tags, so they do not disrupt
the Mac Sparkle updater or Windows release channel.

## YUBSUB desktop app — Windows

A Windows x64 desktop build is developed in [windows-app/](windows-app/README.md)
using the existing Flask downloader and the same interface as the Mac app.
It produces a portable `YUBSUB.exe` package and an Inno Setup installer.
The Windows variant supports single videos, playlists, MP3, FLAC, native
clipboard Paste and Save As, and optional metadata/cover artwork. The official
Windows release uses a distinct `windows-vX.Y.Z` tag and does not replace
the macOS Sparkle update feed. Until CI produces a release, use the Windows
workflow's build artifacts for testing rather than calling it a published app.

## YUBSUB desktop app — macOS

**[Download the official YUBSUB.app](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.11.5)** — choose Intel or Apple Silicon, unzip, and move YUBSUB.app into Applications. It bundles Python, yt-dlp, Deno, FFmpeg/FFprobe and an app window, so the end user **does not install requirements.txt, Python or Homebrew**.

**New in v0.4.3:** The macOS **Paste** button uses the native Mac clipboard instead of WebKit's restricted browser clipboard API. Copy a link, click Paste, and the URL appears in the input; normal browser visitors keep the existing clipboard method.

**Introduced in v0.4.2:** Choose **MP3 or FLAC** for individual videos and entire playlists. MP3 remains the default. The FLAC choice hides MP3 bitrate controls and creates real FLAC files using FFmpeg. Playlists contain numbered files in your chosen format inside one ZIP. FLAC files are larger; they don't restore quality already lost in YouTube's compressed source audio.

**Introduced in v0.4.1:** Individual MP3 downloads now use a native macOS **Save As** dialog, preventing playable audio from opening inside the app. Playlist ZIP downloads are unchanged. Existing v0.4.0 users can try **Check for Updates** to receive v0.4.1.

**Introduced in v0.4.0:** Secure Sparkle-powered update checks, Update Now / Later prompts, and a Check for Updates control in the Mac app. Each architecture receives an authenticated Ed25519-signed ZIP from GitHub Releases. Playlist (default) and Single Video modes remain intact. Existing v0.3.0 users must manually install v0.4.0 once before future updates work. [Owner signing-key setup](mac-app/UPDATING.md).

This release is unsigned (Apple Gatekeeper may warn) and has been built on macOS 15 runners; compatibility with older Macs, including macOS 12, has not been verified on a real device. See [Mac app build details](mac-app/README.md). The older first-time Terminal-based Mac installer remains below for compatibility.

## Download YUBSUB for Mac (no coding required)

**[Download the Mac first-time installer ZIP](https://github.com/godthefather1952/yubsub/releases/download/mac-v0.1.0/YUBSUB-Mac-First-Time-Installer.zip)**

Unzip it, then double-click **Install YUBSUB.command**. The installer sets up required local dependencies, downloads the application from this repository, and puts a **Launch YUBSUB.command** shortcut on your Desktop. Then just double-click the launcher whenever you want to convert playlists at `http://127.0.0.1:8000`. The Mac must be awake while converting; the local server is not publicly exposed.

If macOS asks, right-click the installer and choose **Open**. Installing missing system packages may require administrator approval. This release is intended for macOS and has been syntax/packaging tested, but has not been verified on every macOS version or a fresh machine.


**YUBSUB by 2.wav** is a black-and-yellow branded YouTube / YouTube Music playlist-to-MP3 ZIP tool.

## Troubleshooting: YouTube "Failed to extract any player response"

This error happens **before** MP3 conversion and ZIP creation. yt-dlp received no usable YouTube player API response. It can be caused by an upstream YouTube change, stale extractor/EJS scripts, restrictions on your public IP, or networking issues.

**What the November 2026 repair does:**
- The Docker image updates `yt-dlp[default]` to the latest **nightly** available at build time (including compatible `yt-dlp-ejs` scripts).
- The downloader allows the official GitHub-hosted EJS components when needed by the Deno JS runtime.
- For this specific failure it retries with alternate officially supported YouTube player clients (`web,mweb,tv`).
- It captures the underlying extractor error instead of reporting a misleading missing MP3.
- Two consecutive player-response failures stop a playlist job early with an actionable message instead of attempting all 50 tracks.

**What it cannot fix:** If YouTube refuses requests from your connection, no app update can guarantee downloads. Try again later or from another connection. Never share browser cookies or put them on GitHub or in logs.

To update a **local** Python installation with the same nightly-based yt-dlp release channel:

```sh
python -m pip install --upgrade --pre "yt-dlp[default]"
```

To confirm which version a local server uses, open `http://localhost:5000/api/health` and check the `yt_dlp_version` field. An `ok: true` health result only verifies required binaries, **not** that YouTube allows playback extraction.

## Run locally — Docker

```sh
docker build -t yubsub .
docker run --rm -p 5000:5000 yubsub
```

Open **http://localhost:5000**.

## Run locally without Docker

Install Python 3.11+, FFmpeg including ffprobe, and Deno 2.3+ (recommended; Node 22+ also works).

```sh
python -m pip install -r requirements.txt
python app.py
```

On a Mac:

```sh
brew install ffmpeg deno python
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

## How it works

- Supports public YouTube and YouTube Music URLs containing `list=`.
- Provides 128 / 192 / 256 / 320 kbps MP3 conversion. Re-encoding does **not** increase the quality of the original audio.
- Shows per-track status, ZIP packaging progress, cancellation and skip reasons.
- Produces one ZIP with numbered MP3 files plus `skipped-tracks.txt` if necessary.
- Keeps temporary files for 30 minutes.
- Refreshing the same browser tab can reattach to an existing job while it is still active.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `PORT` | 5000 | Flask / Gunicorn server port |
| `MAX_TRACKS` | 50 | Max playlist items (hard limit 200) |
| `MAX_ACTIVE_JOBS` | 2 | In-process concurrent conversions |
| `MAX_ARCHIVE_MB` | 400 | Combined audio payload cap |
| `MAX_TRACK_MB` | 60 | Per-track max source/output limit |
| `YT_COOKIES` | ./cookies.txt | Optional **private local** session cookies |

The backend is a single-process Flask + yt-dlp + FFmpeg app with threads and temporary local files; it is not intended for high-traffic public conversion without authentication, rate limits and durable job storage.

## Testing

```sh
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

Existing tests mock download/conversion and verify ZIP contents. **A live, authorized YouTube playlist test is still required** on a real internet connection.

## Usage rights

Download only content you own, public-domain media or content you're authorized to save, and comply with applicable law and platform terms. YUBSUB is not affiliated with YouTube.

### SoundCloud

Paste a public HTTPS SoundCloud track, `/sets/` playlist (including colon-delimited `/discover/sets/` recommendation and personalized sets), or `on.soundcloud.com` share link. YUBSUB automatically identifies track versus playlist, including after resolving a short link. MP3, FLAC and WAV reuse existing conversion limits. SoundCloud exports remove the Album field even when optional tagging is off; YouTube and Spotify are unchanged. Private links are not supported. Download only authorized content.
