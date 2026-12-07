# YUBSUB privacy disclosures (pre-release review)

YUBSUB processes links and conversion jobs. Desktop builds run a local conversion service. The hosted web edition sends submitted links and conversion requests to the hosted YUBSUB backend on Render. That backend handles temporary files and job state; the documented temporary-file lifetime is 30 minutes, but logs and hosting-provider retention require separate verification.

Depending on the selected feature, the software makes network requests to YouTube/YouTube Music, Spotify public metadata, Apple Music/iTunes, MusicBrainz, Cover Art Archive and artwork hosts. These services can receive network identifiers and requested URLs or search terms. Update checks contact GitHub; installing or updating dependencies can contact their respective distributors. See [Google](https://policies.google.com/privacy), [Spotify](https://www.spotify.com/legal/privacy-policy/), [Apple](https://www.apple.com/legal/privacy/), [MetaBrainz](https://metabrainz.org/privacy), [GitHub](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement), and [Render](https://render.com/privacy).

Use only media you are authorized to save. Do not publish private session cookies or credentials. Contact producer.2.wav@gmail.com with questions.

This is a preliminary disclosure based on repository documentation, not a completed network/telemetry audit. Before production signing, verify every outbound endpoint, logging, retention, optional data transfers, installation disclosure and opt-out requirements against actual code and deployed configuration. Do not represent this draft as an audited privacy guarantee.
