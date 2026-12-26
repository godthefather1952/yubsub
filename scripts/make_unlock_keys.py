"""Your customer list and the unlock keys for YUBSUB. Run it on your own computer.

    python scripts/make_unlock_keys.py add sam@example.com paid    already paid
    python scripts/make_unlock_keys.py add kim@example.com free    you don't want to charge
    python scripts/make_unlock_keys.py import people.csv           many at once (email, type)
    python scripts/make_unlock_keys.py list                        everyone and their keys
    python scripts/make_unlock_keys.py cancel sam@example.com      stops in the next release

    python scripts/make_unlock_keys.py create 100     100 keys without names, for a payment service
    python scripts/make_unlock_keys.py revoke KEY     cancel one of those

The list is customers.csv in the "YUBSUB unlock keys" folder in your home
folder, next to your private key. Neither belongs on GitHub. Anyone with the
private key can make free unlock keys, so back it up and never share it.
"""
import argparse
import base64
import csv
import json
import os
import re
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
COLUMNS = ["email", "type", "status", "added", "key"]
TYPES = ("paid", "free")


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


def make_key(signer, email=""):
    signed = secrets.token_bytes(trial.ID_BYTES) + email.encode("ascii")
    raw = signed + signer.sign(trial.CONTEXT + signed)
    return trial.PREFIX + "-" + base64.b32encode(raw).decode().rstrip("=")


def clean_email(text):
    email = text.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[a-z0-9][a-z0-9._%+'-]*@[a-z0-9.-]+\.[a-z0-9-]{2,}", email):
        raise SystemExit(f"{text!r} is not an email address. Nothing was changed.")
    return email


def clean_type(text):
    kind = text.strip().lower()
    if kind not in TYPES:
        raise SystemExit(f"{text!r} must be paid or free. Nothing was changed.")
    return kind


def read_customers():
    path = FOLDER / "customers.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def write_customers(people):
    path = FOLDER / "customers.csv"
    temporary = path.with_suffix(".part")
    with temporary.open("w", encoding="utf-8-sig", newline="") as out:
        os.chmod(temporary, 0o600)
        writer = csv.DictWriter(out, COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(people)
    os.replace(temporary, path)


def add_people(wanted):
    """Each (email, type) gets one key. Someone already listed keeps theirs."""
    signer = signing_key()
    people = read_customers()
    active = {person["email"]: person for person in people if person["status"] == "active"}
    for email, kind in wanted:
        if email in active:
            active[email]["type"] = kind
        else:
            active[email] = dict(email=email, type=kind, status="active",
                                 added=time.strftime("%Y-%m-%d"), key=make_key(signer, email))
            people.append(active[email])
    write_customers(people)
    return [active[email] for email in dict.fromkeys(email for email, _ in wanted)]


def read_import(path):
    with open(path, encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.reader(source) if any(cell.strip() for cell in row)]
    if rows and rows[0][0].strip().lower() == "email":
        rows = rows[1:]
    if not rows or any(len(row) < 2 for row in rows):
        raise SystemExit("Each line needs an email and paid or free, such as: sam@example.com,paid")
    return [(clean_email(row[0]), clean_type(row[1])) for row in rows]


def cancel_key(key):
    found = trial.read_key(key)
    if not found:
        raise SystemExit("That is not one of your keys.")
    values = read_settings()
    if found[0] not in values["revoked_keys"]:
        values["revoked_keys"].append(found[0])
        write_settings(values)


def main(arguments=None):
    parser = argparse.ArgumentParser(description="YUBSUB customers and unlock keys.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="give one person a key")
    add.add_argument("email")
    add.add_argument("type", choices=TYPES)
    commands.add_parser("import", help="add many people from a CSV file").add_argument("file")
    commands.add_parser("list", help="show everyone and their keys")
    commands.add_parser("cancel", help="cancel one person's key").add_argument("email")
    commands.add_parser("create", help="make keys without names").add_argument("number", type=int)
    commands.add_parser("revoke", help="cancel a key without a name").add_argument("key")
    options = parser.parse_args(arguments)
    if options.command == "add":
        person, = add_people([(clean_email(options.email), options.type)])
        print(f"{person['email']} ({person['type']}). Send them this key:\n\n{person['key']}\n")
    elif options.command == "import":
        people = add_people(read_import(options.file))
        print(f"{len(people)} people are on the list. Their keys are in {FOLDER / 'customers.csv'}")
    elif options.command == "list":
        for person in read_customers():
            print(f"{person['email']}  {person['type']}  {person['status']}\n  {person['key']}")
    elif options.command == "cancel":
        email = clean_email(options.email)
        people = read_customers()
        matches = [p for p in people if p["email"] == email and p["status"] == "active"]
        if not matches:
            raise SystemExit(f"{email} has no active key.")
        for person in matches:
            cancel_key(person["key"])
            person["status"] = "cancelled"
        write_customers(people)
        print("Cancelled. Commit trial.json; the key stops working in the next release.")
    elif options.command == "create":
        if not 1 <= options.number <= 10000:
            raise SystemExit("Choose between 1 and 10000 keys.")
        signer = signing_key()
        path = FOLDER / time.strftime("keys-%Y-%m-%d-%H%M%S.txt")
        path.write_text("".join(make_key(signer) + "\n" for _ in range(options.number)))
        print(f"{options.number} keys, one per line: {path}")
    else:
        cancel_key(options.key)
        print("Cancelled. Commit trial.json; the key stops working in the next release.")


if __name__ == "__main__":
    main()
