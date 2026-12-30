# Trial, subscriptions and personal keys (owner guide)

YUBSUB gives each computer 35 free songs. After that, people subscribe for
$5.99 a month or $25.99 a year.

**New subscriptions are paused** while `trial.json` says
`"subscriptions_paused": true`. The app then shows no plans or payment links.
Existing Gumroad subscriptions and personal keys keep working. To reopen, put the
new payment links in `plans`, set it to `false` and release.

While paused, do not delete the product on Gumroad or change `gumroad_product_id`.
The app uses both to check existing subscribers' keys.

- Only songs that finish count. Failed and cancelled songs are free.
- A playlist longer than the free songs left stops when they run out.
- People updating from an older version get the same 35 songs.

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

## Subscribers (Whop)

Off while `whop_verify_url` in `trial.json` is empty. Gumroad keys and personal
keys work the same whether it is on or off.

The app never talks to Whop itself, because Whop's API key must stay on a server.
It asks `supabase/functions/whop-license-verify`, which asks Whop and answers only
whether the key works, when it ends and whether it is monthly or yearly.

1. In Whop, make an API key with only the `member:basic:read` permission.
2. In Supabase, add the secrets `WHOP_API_KEY` and `WHOP_PRODUCT_ID` (`prod_...`).
3. Deploy the function with JWT verification off.
4. Put its address in `whop_verify_url`, then test a real Whop key.

- **Cancelled:** works until the time they paid for runs out.
- **Renewal failed:** keeps working while Whop retries, then stops.
- **Server or Whop down:** nobody is locked out for at least a week.

## People you name (personal keys)

Use the **YUBSUB Key Maker**, a small program for Windows and Mac. It works
offline. Nobody gets a key unless you put something under Ends for them.

1. Your Excel sheet needs a column headed **Email** and one headed **Ends**.
   Under Ends, put `lifetime` or a date. Leave it empty for everyone who gets no
   key. Any other columns are yours and are kept.
2. Open the Key Maker, choose the file and click **Make keys**.
3. It saves a copy next to your sheet, such as `customers with keys.xlsx`, with a
   **YUBSUB key** column. Your own sheet is never changed.

Run it again whenever you add people. The same person with the same end date
always gets the same key, on either computer.

**Two computers:** click **Make my private key** on the first one only, then
**Save a backup** to a USB drive. On the second, click **Choose backup file**.
Never email the private key, put it in a chat or commit it.

**Cancelling:** `python scripts/cancel_key.py KEY`, then release. A cancelled
person who comes back needs a different end date to get a new key. Changing
someone's end date does not stop the key they already have.

## Turn it on for real

1. On Gumroad, make one membership product with a monthly and a yearly price, and
   turn on license keys for it.
2. In `trial.json`, set `gumroad_product_id`, and the `url` of both plans to the
   product's page.
3. Empty `revoked_keys`, and set `test_setup` to `false`.
4. In the Key Maker, click **Copy app code** and put that code in
   `unlock_public_key`. It is safe to share.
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
