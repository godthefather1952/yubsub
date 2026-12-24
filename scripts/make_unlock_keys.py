"""Make the unlock keys people receive when they buy YUBSUB. Run it yourself.

    python scripts/make_unlock_keys.py create 100     100 new keys in a text file
    python scripts/make_unlock_keys.py revoke KEY     stop one key in the next release

The first run creates your private key in the "YUBSUB unlock keys" folder in
your home folder and puts the matching public key in trial.json. Anyone with
the private key can make free unlock keys, so back it up and never share it.
"""
import argparse
import base64
import json
import os
import secrets
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import trial  # noqa: E402

FOLDER = Path.home() / "YUBSUB unlock keys"
SETTINGS = ROOT / "trial.json"


def read_settings():
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def write_settings(values):
    SETTINGS.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")


def signing_key():
    path = FOLDER / "private-key.txt"
    values = read_settings()
    if path.is_file():
        key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text().strip()))
    elif values["unlock_public_key"]:
        raise SystemExit(f"trial.json already has a public key, but its private key is not in "
                         f"{path}. Restore your backup. A new key would make every sold key stop working.")
    else:
        key = Ed25519PrivateKey.generate()
        FOLDER.mkdir(parents=True, exist_ok=True)
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(base64.b64encode(raw).decode() + "\n")
        print(f"Created your private key: {path}\nBack it up and never share it.")
    public = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    if values["unlock_public_key"] and values["unlock_public_key"] != public:
        raise SystemExit("trial.json has a different public key. Nothing was changed.")
    if not values["unlock_public_key"]:
        values["unlock_public_key"] = public
        write_settings(values)
        print("Added the public key to trial.json. Commit that file.")
    return key


def make_key(signer):
    identity = secrets.token_bytes(trial.ID_BYTES)
    raw = identity + signer.sign(trial.CONTEXT + identity)
    return trial.PREFIX + "-" + base64.b32encode(raw).decode().rstrip("=")


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Make or revoke YUBSUB unlock keys.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create").add_argument("number", type=int)
    commands.add_parser("revoke").add_argument("key")
    options = parser.parse_args(arguments)
    if options.command == "create":
        if not 1 <= options.number <= 10000:
            raise SystemExit("Choose between 1 and 10000 keys.")
        signer = signing_key()
        path = FOLDER / time.strftime("keys-%Y-%m-%d-%H%M%S.txt")
        path.write_text("".join(make_key(signer) + "\n" for _ in range(options.number)))
        print(f"{options.number} keys, one per line: {path}")
    else:
        identity = trial.key_id(options.key)
        if not identity:
            raise SystemExit("That is not one of your keys.")
        values = read_settings()
        if identity not in values["revoked_keys"]:
            values["revoked_keys"].append(identity)
            write_settings(values)
        print("Revoked. Commit trial.json; the key stops working in the next release.")


if __name__ == "__main__":
    main()
