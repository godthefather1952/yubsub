# YUBSUB Desktop v0.8.0 — SoundCloud and a new look

## New
- SoundCloud tracks, sets, Discover playlists and share links, exported as MP3,
  FLAC or WAV with artwork. The Album field is left blank.
- Better Spotify matching, including non-Latin titles and collaborations. If one
  verified recording fails to download, YUBSUB tries another.
- Missing Spotify album names are looked up separately from artwork.
- Animated dot background that follows the pointer, smoother format and bitrate
  sliders, and a playlist preview you can scroll through.
- Windows and Linux: a soft bounce at the top and bottom of the page.

## Fixed
- Spotify songs with a percent sign or brackets in the title now download.
- Songs that cannot be downloaded are listed simply as "Song failed".

## Important
- Spotify links identify songs; the audio comes from matching YouTube recordings,
  so an occasional match may be a different recording.
- No protected Spotify stream extraction or decryption.
- Download only audio you own or are permitted to save.
- Converting audio to FLAC cannot recover lost fidelity. WAV artwork display
  depends on the player.
- Updates remain signed and require the user's approval.

## Rollback
- [macOS v0.7.1](https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.7.1)
- [Windows v0.7.1](https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.7.1)
- [Linux and ChromeOS v0.7.1](https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.7.1)
