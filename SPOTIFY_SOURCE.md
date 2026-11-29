# YUBSUB 0.6 — Spotify source adapters (development)

This branch adds a source-aware UI and optional Spotify adapter without
altering the production YouTube conversion engine. It is a development
feature, **not a released or verified Spotify downloader**.

## User experience

1. Pick **YouTube** or **Spotify** (pasting a recognized URL auto-selects).
2. Spotify supports public track, playlist and album links. The app shows a
   track preview when a provider is configured and responds successfully.
3. Choose MP3, FLAC or WAV. YouTube retains its existing complete workflow.
4. A source-specific worker performs retrieval, FFmpeg conversion, best-effort
   metadata tagging, and ZIP packaging via the same job/status/download API.

## Provider design

- All Spotify-specific network calls are isolated in `spotify_source.py`.
- Current experimental adapter: **SpotMate**, an unaffiliated third-party
  conversion service with undocumented endpoints. It is not a direct Spotify
  decryptor, does not call Spotify's developer Web API, and does not
  implement any DRM circumvention.
- **Disabled by default**. To enable an installation explicitly:
  `YUBSUB_SPOTMATE_ENABLED=1`.
- Without the flag, existing YouTube conversion works normally. Spotify mode
  visibly reports that the provider is not configured; the server refuses
  Spotify jobs with HTTP 503 rather than accepting jobs that cannot finish.
- Preview uses provider track listing. Only parsed Spotify track URLs reach
  the provider. The app rejects arbitrary URL hosts and credentials.
- Downloads use bounded HTTPS requests, deny local/reserved IP ranges and
  unsafe redirects, and do not forward cookies to the audio CDN.
- Playlist and album jobs enforce YUBSUB's existing track/archive limits.
- SpotMate can alter its CSRF requirements, response shape, or audio host at
  any time. Successful mocked tests do **not** establish live compatibility.

## Release criteria

1. Run the entire existing Python/web tests and Mac, Windows and ChromeOS CI.
2. On a private development installation, enable the provider and test one
   Spotify track link and one album/playlist with appropriate permissions.
3. Verify returned file contents with `ffprobe` and check audio source,
   exact song version, duration, cover art and output bitrates.
4. Test Playlists (including pagination/truncation), long track names,
   cancellations, errors and 429/service interruptions.
5. Confirm the implementation and distribution comply with any service
   terms and applicable rights; obtain rights to audio you download.
6. Only after live tests succeed should we plan the signed multi-platform
   v0.6 release and web deployment. No production deployment is triggered
   by merging this branch unless explicitly approved.

**Provider reliability:** for a commercially reliable product, prefer
documented provider contracts and an owned/authorized audio library, or
offer multiple approved providers behind this same interface. A
third-party website's private converter routes are not an SLA.
