# Trial, subscriptions and personal keys (owner guide)

YUBSUB gives each computer 25 free songs. After that, people subscribe for
$5.99 a month or $25.99 a year.

- Only songs that finish count. Failed and cancelled songs are free.
- A playlist longer than the free songs left stops when they run out.
- People updating from an older version get the same 25 songs.

**While `trial.json` says `"test_setup": true`, it has a throwaway key, fake
payment links and pretend subscriptions.** GitHub refuses to release a build
made that way.

## Subscribers (Gumroad)

Gumroad takes the payment and gives each buyer a license key. They paste it into
YUBSUB once. The app checks it with Gumroad once a day.

- **Cancelled:** works until the time they paid for runs out.
- **Payment failed for good, refunded or charged back:** stops at the next check.
- **Offline:** works for at least a week, then asks them to reconnect.
- **Subscribes again:** the same key starts working again.

The app sends Gumroad only the license key and product ID.

## People you name (personal keys)

Nobody gets a personal key unless you name them and say how long it lasts.
Run these on your own computer, from a checkout of this project:

```bash
python -m pip install -r requirements.txt cryptography

python scripts/make_unlock_keys.py add kim@example.com free lifetime
python scripts/make_unlock_keys.py add sam@example.com paid 2027-12-31
python scripts/make_unlock_keys.py import people.csv         # many at once
python scripts/make_unlock_keys.py list                      # everyone and their keys
python scripts/make_unlock_keys.py cancel sam@example.com    # stops in the next release
```

For `import`, put one person on each line: `kim@example.com,free,lifetime`.
If any line is wrong or incomplete, nothing is added.

`paid` and `free` are notes for you. Both unlock everything until the date you
chose, without internet.

The list is `customers.csv` in the "YUBSUB unlock keys" folder in your home
folder, next to your private key. Back up that folder. Never commit it or share
it. For a mail merge, use only the rows whose status is `active`.

## Turn it on for real

1. On Gumroad, make one membership product with a monthly and a yearly price, and
   turn on license keys for it.
2. In `trial.json`, set `gumroad_product_id`, and the `url` of both plans to the
   product's page.
3. Empty `unlock_public_key` and `revoked_keys`, and set `test_setup` to `false`.
4. Name your first person as above. The first run creates your private key and
   puts the matching public key in `trial.json`.
5. Commit `trial.json` and release as usual. Every copy from v0.10.0 on must update.
6. Send the personal keys after the release. Older versions have nowhere to paste one.

Prices are set on Gumroad. Change `trial.json` to match, because it only sets
what the app shows.

## Limits

- A key works on any number of computers.
- The count and last check are in a file on the person's computer. Someone
  technical can change it.
- This repository is public, so anyone can build a copy without the trial.
- Old releases have no trial. v0.10.0 must update when it is online, but v0.9.0
  and earlier keep working for free on any computer that has them.

## Test copies

These pretend subscription keys work only in test copies: `TEST-MONTHLY`,
`TEST-YEARLY`, `TEST-CANCELLED` (ends in three days) and `TEST-ENDED` (refused).

To start the trial again, quit YUBSUB, delete this file, then open YUBSUB:

- Windows: `%APPDATA%\YUBSUB\trial.json`
- Mac: `~/Library/Application Support/YUBSUB/trial.json`
- Linux and ChromeOS: `~/.config/yubsub/trial.json`
