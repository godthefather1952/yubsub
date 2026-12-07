# Code signing policy

YUBSUB by 2.wav is preparing an application for free Windows code signing through [SignPath.io](https://signpath.io/) and [SignPath Foundation](https://signpath.org/). No Foundation signature or approval is claimed until granted.

Proposed maintainer, committer, reviewer and release approver: [godthefather1952](https://github.com/godthefather1952). External contributions require maintainer review. Every signing request requires manual maintainer approval. All contributors with repository/signing access must use MFA; actual enrollment must be confirmed before production signing.

Only YUBSUB-owned artifacts built from reviewed source in GitHub-hosted Actions are submitted. Never submit upstream binaries individually or overwrite upstream signatures. The Windows installer contains a Microsoft-signed WebView2 bootstrapper; obtain explicit Foundation eligibility confirmation or remove it in favor of an approved installation strategy before submitting the installer.

The Windows executable must be signed before packaging, then the completed installer signed and both signatures verified before the final ZIP and updater manifest are published. Preserve the existing Ed25519 update trust chain and compute hashes after signing. No unsigned fallback for a production signing workflow. macOS uses ad hoc signatures and Ed25519 update signatures, not Developer ID or Apple notarization. Gatekeeper warnings can remain.

See [privacy disclosures](PRIVACY.md), [dependency review](THIRD_PARTY_REVIEW.md), and the [SignPath conditions](https://signpath.org/terms).

Once approved, update the home/download/release pages with the Foundation's required attribution and confirmed roles. SignPath Foundation will be the certificate publisher, not 2.wav.
