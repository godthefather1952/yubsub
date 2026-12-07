# YUBSUB Desktop v0.7.0 — Apple Music Link Recognition

## What's new
- Recognize public Apple Music song, album, and playlist URLs and auto-select the source and conversion mode in the existing interface.
- Preview song titles, artists, duration, album information, and compatible public cover art where available.
- Reuse YUBSUB's independent YouTube recording matcher for audio the user has permission to save. As with Spotify, Apple Music itself is not the audio download source.
- Continue MP3, FLAC, and WAV export, ordered playlist ZIP archives, cover-art verification, and skipped-track/missing-artwork reports.
- Preserve YouTube and Spotify support from v0.6.2, including automatic track-by-track matching and Spotify artwork fallbacks.
- Fix album mode selection for Apple Music album links; update desktop versions to 0.7.0 across Windows, macOS, and ChromeOS.

## Scope and limitations
- **No Apple Music streaming audio or DRM circumvention.** The application reads public metadata; compatible recordings, when available and authorized, come from independently accessible sources.
- Personal/private Apple Music playlists and playlists without a public track list are not supported.
- Actual recording matches vary with title, artist, mix, source restrictions, and available authorized recordings. If no confident match exists, a song may be skipped.
- Public Apple Music page structures and iTunes lookup responses may change or be unavailable in some regions.
- Apple is not affiliated with or endorsing YUBSUB. Apple metadata/artwork use in a commercial download product requires a separate rights and terms review.
- Cover art embedded into WAV files may not display in every player. Formats such as FLAC preserve the source's fidelity; converting low-bitrate audio to FLAC does not restore lost quality.
- The built-in updater requires signed releases and does not silently install updates.
- Only process recordings you own or are authorized to save. Respect service terms and copyright.

## Verification
- Public Apple Music playlist (50 track metadata rows), album (18 tracks), and song (1 track) retrieved from live public endpoints.
- Public artwork URL validation passed for all three tested link types.
- Automated Python, front-end, and Windows/macOS/ChromeOS build checks run on the tagged commit.
- No claim is made that live Apple-link-to-YouTube audio downloads are universally successful; releases are dependent on source accessibility.

## Rollback
- Last stable predecessor: v0.6.2
- macOS: https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.6.2
- Windows: https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.6.2
- ChromeOS: https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.6.2
