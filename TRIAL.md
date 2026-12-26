# Trial, customers and unlock keys (owner guide)

YUBSUB gives each computer 25 free songs, then asks for one payment of $9.99.

- Only songs that finish count. Failed and cancelled songs are free.
- A playlist longer than the free songs left stops when they run out.
- People updating from an older version get the same 25 songs, then have to pay.
- Unlock keys work offline and don't expire.

**While `trial.json` says `"test_setup": true`, it has a throwaway key and a fake
payment link.** GitHub refuses to release a build made that way.

## Your customer list

Run these on your own computer, from a checkout of this project:

```bash
python -m pip install -r requirements.txt cryptography

python scripts/make_unlock_keys.py add sam@example.com paid   # already paid
python scripts/make_unlock_keys.py add kim@example.com free   # you don't want to charge
python scripts/make_unlock_keys.py import people.csv          # many at once
python scripts/make_unlock_keys.py list                       # everyone and their keys
python scripts/make_unlock_keys.py cancel sam@example.com     # stops in the next release
```

For `import`, put one person on each line: `sam@example.com,paid`.

Each person gets their own key. Send it to them; they paste it into YUBSUB once,
and the app shows "Unlocked for sam@example.com". The app cannot recognise an
email by itself, so being on the list does nothing until they paste their key.

The list is `customers.csv` in the "YUBSUB unlock keys" folder in your home
folder, next to your private key. Back up that folder. Never commit it or share it.

## Turn the trial on for real

1. In `trial.json`, empty `unlock_public_key` and `revoked_keys`, and set
   `test_setup` to `false`.
2. Add your customers as above. The first run creates your private key and puts
   the matching public key in `trial.json`.
3. For new buyers, run `python scripts/make_unlock_keys.py create 100` and give
   those keys to your payment service so each buyer receives one.
4. Put your payment page's address in `buy_url`. It must start with `https://`.
5. Commit `trial.json` and release as usual. Every copy from v0.10.0 on must update.

## Later

- Price or number of songs: edit `trial.json`. Also change the price on your payment page.
- A refund or leaked key: `cancel EMAIL`, or `revoke KEY` for a key without a name. Then release.

## Limits

- One key works on any number of computers, because no server checks it.
- The count is a file on the person's computer. Someone technical can reset it.
- This repository is public, so anyone can build a copy without the trial.
- Old releases have no trial. v0.10.0 must update when it is online, but v0.9.0
  and earlier keep working for free on any computer that has them.

## Start the trial again when testing

Quit YUBSUB, delete this file, then open YUBSUB:

- Windows: `%APPDATA%\YUBSUB\trial.json`
- Mac: `~/Library/Application Support/YUBSUB/trial.json`
- Linux and ChromeOS: `~/.config/yubsub/trial.json`
