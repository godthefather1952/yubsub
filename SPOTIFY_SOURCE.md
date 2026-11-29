# YUBSUB 0.6 — Paste a Spotify link, download matching audio

**Development branch, not yet in the released YUBSUB app.**

## The user workflow

1. Copy a Spotify song link.
2. Paste it into YUBSUB. The app detects Spotify and selects Single Track.
3. Pick MP3 (default), FLAC, or WAV, and click **DOWNLOAD SONG**.
4. YUBSUB identifies the song, searches independently available YouTube audio,
   scores the candidates by title, artist, duration and recording version,
   and automatically retrieves the best *unambiguous* recording.
5. The current converter tags and exports a single audio file. For ambiguous
   titles, users see compatible candidates to review instead of silently
   getting the wrong song.

No Spotify developer account, SpotMate, music folders, manifest JSON,
playlist export or external conversion websites are required.

## How the engine works

- Spotify metadata: read the public Spotify embed (server-rendered
  __NEXT_DATA__) for title, artist and duration, without using a developer
  access token. Fall back to Spotify's public oEmbed for single-track titles.
  Because title-only metadata cannot independently prove the artist or
  recording identity, the fallback requires a manual confirmation.
- Catalog search: YUBSUB's own yt-dlp extracts YouTube search results.
  Prefers a verified title/artist pair and matching duration; filters live,
  remixes, instrumentals, karaoke, covers and other mismatched versions.
- Audio: YUBSUB's own yt-dlp downloads the chosen YouTube recording, which
  FFmpeg converts to MP3, FLAC or WAV. These formats do not improve the
  source's original audio quality.
- A Spotify **album or playlist** link also uses the public embed's exposed
  trackList when available. If Spotify doesn't expose that list, YUBSUB
  politely directs the user to a single track link. Track matching is
  applied independently to every track; problematic tracks are reported.
- The source catalog, provider IDs and recording-selection flow are internal
  to YUBSUB. No external converter website or SpotMate API is involved.
- Strict URL parsing prevents arbitrary URL input, and source candidates are
  limited to verified 11-character YouTube IDs. The download worker has size
  limits, cancellation and retry support.

## Important distinction

**Spotify links identify songs; the downloadable audio comes from YouTube,
not from Spotify's protected streams.** The sound or master may differ
between sources, and some songs may have no usable match. This feature does
not decrypt, record or extract Spotify's streams. Only download material you
have the right to save.

## Optional advanced local-library mode

Users who prefer to match against audio they own can explicitly set
YUBSUB_LOCAL_LIBRARY_DIR to an existing dedicated music folder. In that
optional mode, YUBSUB uses local audio files rather than searching YouTube.
For precise track and playlist mapping, a yubsub-spotify.json manifest is
supported. The public Render service cannot read local music files, and
local-library requests are restricted to loopback. This advanced option is
**not required** for the standard Spotify-link workflow.

## Release gates

The Python regression suite, JavaScript checks and cross-platform build
jobs must pass. Public Spotify embed shapes and YouTube search/download
availability are external dependencies and can change, so live device
testing with authorized source material is required. Keep production v0.5.1
unchanged until the v0.6 feature has actually been tested.
