"""Cancel a personal key. It stops working in the next YUBSUB release.

    python scripts/cancel_key.py YUBSUB-...

This only needs the key itself, not the private key.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import trial  # noqa: E402


def cancel(text, settings=ROOT / "trial.json"):
    values = json.loads(settings.read_text(encoding="utf-8"))
    trial.settings = lambda: values
    key = trial.read_key(text)
    if not key:
        raise SystemExit("That is not one of your keys.")
    if key.id not in values["revoked_keys"]:
        values["revoked_keys"].append(key.id)
        settings.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    return key


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f"Cancelled {cancel(sys.argv[1]).email}. Commit trial.json and release.")
