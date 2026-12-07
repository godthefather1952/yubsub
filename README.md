# YUBSUB — Playlist in. Audio out.

## License and code signing policy

Copyright © 2026 Uriah Chanda (2.wav). YUBSUB-owned source is licensed under [GPL-3.0-only](LICENSE); third-party components retain their own licenses. See [Code signing policy](CODE_SIGNING.md), [privacy disclosures](PRIVACY.md), and [third-party review](THIRD_PARTY_REVIEW.md). Free Windows signing is pending SignPath Foundation approval; macOS ad hoc signing is not Apple notarization.

## Release channels and safe fallback

**Stable — v0.7.0:** Adds public Apple Music song, album and playlist link recognition
alongside YouTube and Spotify. Apple Music and Spotify provide metadata only; the
actual conversion pipeline matches separately available YouTube recordings, and
users must have permission to save the audio.

- [Download v0.7.0 for Mac](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.7.0)
- [Download v0.7.0 for Windows](https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.7.0)
- [Download v0.7.0 for ChromeOS](https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.7.0)

**Previous stable — v0.6.2:** Official signed update manifests and platform
installers are preserved for rollback if the new source causes issues.
- [Windows v0.6.2](https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.6.2)
- [macOS v0.6.2](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.6.2)
- [ChromeOS v0.6.2](https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.6.2)

The public Apple Music reader uses Apple's public page metadata and the iTunes
lookup API without user credentials. It does not access encrypted Apple Music
streaming audio. Personal/private playlists are unsupported. Commercial use of
Apple metadata and cover artwork is subject to Apple's terms and permissions.
Testing public metadata does not verify real playback/download availability.

## YUBSUB desktop app — ChromeOS Linux

The ChromeOS edition installs as a Debian Linux application on supported
Chromebooks. It offers the shared local MP3/FLAC downloader, single/playlist
conversion, metadata/artwork, browser-native clipboard and saving, and verified
user-controlled updates. Builds use native amd64 and arm64 GitHub runners and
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

**[Download the official YUBSUB.app](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.4.3)** — choose Intel or Apple Silicon, unzip, and move YUBSUB.app into Applications. It bundles Python, yt-dlp, Deno, FFmpeg/FFprobe and an app window, so the end user **does not install requirements.txt, Python or Homebrew**.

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

## Website: GitHub Pages at yubsub.godthefather1952.com

The **webpage lives on GitHub Pages**. Python, yt-dlp, Deno, and FFmpeg still run in a small separate server because GitHub Pages only hosts static files.

This repository supports **both** GitHub Pages publishing options:
- **Deploy from a branch:** the default branch (`claude/dreamy-keller-yy8w56`), directory `/(root)`. The root `index.html` and `CNAME` are included for this path.
- **GitHub Actions (preferred):** use the committed `.github/workflows/pages.yml`. It publishes `static/index.html`, generates the API configuration, and deploys the page after changes to the default branch.

### Restore GitHub Pages

1. Go to **[Repository Settings → Pages](https://github.com/godthefather1952/yubsub/settings/pages)**.
2. Under **Build and deployment**, choose **GitHub Actions**. If you prefer the old branch method, choose **Deploy from a branch**, `claude/dreamy-keller-yy8w56`, `/(root)`, and save.
3. Under **Custom domain**, enter `yubsub.godthefather1952.com`, save, and enable **Enforce HTTPS** after your certificate becomes available.
4. At your domain DNS host, set a **CNAME** record with **Name/Host** `yubsub` and **Target/Value** `godthefather1952.github.io` (not `godthefather1952.github.io/yubsub`). Do not replace records for your main domain.
5. Check **[GitHub Actions](https://github.com/godthefather1952/yubsub/actions)** for the **Publish YUBSUB to GitHub Pages** workflow. You can trigger it manually under **Run workflow** if necessary.

The root `CNAME` contains the intended hostname. GitHub Pages **still requires configuring the custom domain in repository Settings**; a CNAME file alone does not change the repository's Pages settings.

### Conversion engine — already connected to Render

The converter already exists in your **My Workspace** as the Render web service **yubsub**:

- API base: **https://yubsub.onrender.com**
- Health endpoint: `https://yubsub.onrender.com/api/health`
- Render dashboard: https://dashboard.render.com/web/srv-dbqi1ptbedkc73dm9v5g
- Source branch: `claude/dreamy-keller-yy8w56`
- Runtime: Docker (Python + yt-dlp + FFmpeg + Deno)

The GitHub Pages frontend now points at this **existing backend** automatically:
- **GitHub Actions deployment:** `.github/workflows/pages.yml` defaults `YUBSUB_API_BASE_URL` to `https://yubsub.onrender.com`, and also allows an optional repository variable of the same name to override it.
- **Branch-based Pages deployment:** `static/config.js` already contains `https://yubsub.onrender.com` and the root `index.html` loads it.

You **do not need to create another Render service** or set an Actions variable for the current deployment.

GitHub Pages remains the public website at `https://yubsub.godthefather1952.com`; Render is only the conversion API. CORS on the backend allows the custom domain and the default `godthefather1952.github.io` origin.

**Important:** The Render free service may take time to wake up after inactivity, and YouTube may challenge or block cloud datacenter IPs. Neither a successful deployment nor a passing mocked test guarantees actual playlist extraction; do an end-to-end test with a small playlist you have permission to download. Restarting/free-host sleep can erase temporary in-progress ZIP jobs. Never publish YouTube session cookies.

**Local alternative:** Run the Docker service locally (below). The Flask app serves the same one-page interface at `http://localhost:5000` and processes audio through your own internet connection.

## Troubleshooting: YouTube "Failed to extract any player response"

This error happens **before** MP3 conversion and ZIP creation. yt-dlp received no usable YouTube player API response. It can be caused by an upstream YouTube change, stale extractor/EJS scripts, restrictions on the host's public IP, or networking issues.

**What the November 2026 repair does:**
- Render's Docker image now updates `yt-dlp[default]` to the latest **nightly** available at build time (including compatible `yt-dlp-ejs` scripts).
- The downloader allows the official GitHub-hosted EJS components when needed by the Deno JS runtime.
- For this specific failure it retries with alternate officially supported YouTube player clients (`web,mweb,tv`).
- It captures the underlying extractor error instead of reporting a misleading missing MP3.
- Two consecutive player-response failures stop a playlist job early with an actionable message instead of attempting all 50 tracks.
- `/api/health` exposes `yt_dlp_version` so you can confirm the server actually updated.

**What it cannot fix:** If YouTube refuses requests from Render's public datacenter IP, no app update can guarantee downloads. Confirm by testing from your Mac or another authorized residential connection. You can run the exact same app locally using the Docker or Python commands below. Do not add browser cookies to GitHub, publicly hosted environment variables, or logs.

To update a **local** Python installation with the same nightly-based yt-dlp release channel:

```sh
python -m pip install --upgrade --pre "yt-dlp[default]"
```

To confirm which version the **deployed server** uses, open `https://yubsub.onrender.com/api/health` and check the `yt_dlp_version` field. An `ok: true` health result only verifies required binaries, **not** that YouTube allows playback extraction.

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
| `MAX_ACTIVE_JOBS` | 2 | In-process concurrent conversions (Render: 1) |
| `MAX_ARCHIVE_MB` | 400 | Combined audio payload cap |
| `MAX_TRACK_MB` | 60 | Per-track max source/output limit |
| `YT_COOKIES` | ./cookies.txt | Optional **private local** session cookies |

The backend is a single-process Flask + yt-dlp + FFmpeg app with threads and temporary local files; it is not intended for high-traffic public conversion without authentication, rate limits and durable job storage.

## Testing

```sh
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

Existing tests mock download/conversion and verify ZIP contents. CI also tests Pages CORS and frontend JavaScript syntax. **A live, authorized YouTube playlist test is still required** for the actual deployed backend and internet connection.

## Usage rights

Download only content you own, public-domain media or content you're authorized to save, and comply with applicable law and platform terms. YUBSUB is not affiliated with YouTube.
