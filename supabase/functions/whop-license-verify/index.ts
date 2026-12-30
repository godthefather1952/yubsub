// Answers one question for the YUBSUB app: is this Whop license key still good?
// The app sends {"key": "..."}. Only this function holds the Whop API key.
//
// Secrets to set in Supabase:
//   WHOP_API_KEY     a Whop API key with only the member:basic:read permission
//   WHOP_PRODUCT_ID  the product that unlocks YUBSUB, starting with prod_
//   WHOP_API_BASE    optional: https://sandbox-api.whop.com/api/v1 while testing
//
// Deploy with JWT verification off, because the app has no Supabase login.
// Nothing about the buyer is ever returned or logged.

// past_due stays valid while Whop retries a failed renewal.
const VALID = ["active", "trialing", "completed", "past_due"];

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });

async function readKey(req: Request): Promise<string | null> {
  if (Number(req.headers.get("content-length") ?? "0") > 1024) return null;
  try {
    const text = await req.text();
    const key = text.length <= 1024 ? JSON.parse(text)?.key : null;
    // No underscore: Whop also accepts membership IDs (mem_...) here, and an ID
    // is not a license key.
    return typeof key === "string" && /^[A-Za-z0-9-]{8,80}$/.test(key) ? key : null;
  } catch {
    return null;
  }
}

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return json({ error: "method_not_allowed" }, 405);
  const apiKey = Deno.env.get("WHOP_API_KEY");
  const product = Deno.env.get("WHOP_PRODUCT_ID");
  if (!apiKey || !product?.startsWith("prod_")) return json({ error: "not_configured" }, 503);
  const key = await readKey(req);
  if (!key) return json({ error: "invalid_request" }, 400);

  const base = Deno.env.get("WHOP_API_BASE") ?? "https://api.whop.com/api/v1";
  try {
    const answer = await fetch(base + "/memberships/" + encodeURIComponent(key), {
      headers: { authorization: "Bearer " + apiKey },
      signal: AbortSignal.timeout(6000),
    });
    if (answer.status === 404) return json({ known: false });
    // Any other problem is ours or Whop's. It must never look like an ended key.
    if (!answer.ok) {
      console.error("Whop answered", answer.status);
      return json({ error: "temporarily_unavailable" }, 503);
    }
    const found = await answer.json();
    if (typeof found?.status !== "string") throw new Error("Unexpected answer from Whop");
    const same = String(found.license_key ?? "").toUpperCase() === key.toUpperCase();
    if (!same || found.product_id !== product) return json({ known: false });
    const days = found.billing_period_days;
    return json({
      known: true,
      active: VALID.includes(found.status),
      // Set only when access is due to stop. A renewing membership has no end.
      ends: (found.cancel_at_period_end ? found.current_period_end : null) ??
        found.expires_at ?? null,
      plan: days >= 360 ? "yearly" : days >= 28 && days <= 31 ? "monthly" : "",
    });
  } catch (error) {
    console.error("Could not check a key:", error instanceof Error ? error.name : "unknown");
    return json({ error: "temporarily_unavailable" }, 503);
  }
});
