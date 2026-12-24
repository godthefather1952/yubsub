# Trial and unlock keys (owner setup)

YUBSUB gives each computer 25 free songs, then asks for one payment of $9.99.

- Only songs that finish count. Failed and cancelled songs are free.
- A playlist longer than the free songs left stops when they run out.
- People updating from an older version get the same 25 songs, then have to pay.
- Unlock keys work offline and don't expire.

**The trial is off until you finish the steps below.** Until then the app has no limit.

## Turn it on

1. On your own computer, from a checkout of this project:

   ```bash
   python -m pip install -r requirements.txt cryptography
   python scripts/make_unlock_keys.py create 100
   ```

   This makes a private key and 100 unlock keys in the "YUBSUB unlock keys"
   folder in your home folder, and adds the public key to `trial.json`.
   Back up the private key. Never commit it or share it.
2. Give the 100 keys to your payment service so each buyer receives one.
3. Put your payment page's address in `buy_url` in `trial.json`. It must start with `https://`.
4. Commit `trial.json` and release as usual. Every copy from v0.10.0 on must update.

## Later

- Price or number of songs: edit `trial.json`. Also change the price on your payment page.
- A refund or leaked key: `python scripts/make_unlock_keys.py revoke KEY`, then release.

## Limits

- One key works on any number of computers, because no server checks it.
- The count is a file on the person's computer. Someone technical can reset it.
- This repository is public, so anyone can build a copy without the trial.
- Old releases have no trial. v0.10.0 must update when it is online, but v0.9.0
  and earlier keep working for free on any computer that has them.
