// Send email from the CRM through the signed-in user's own Gmail account (Gmail API, scope gmail.send only).
//
//   POST {action:"status"}                         -> is Gmail set up / connected, and as which address
//   POST {action:"start", return_to}               -> the Google sign-in URL to open
//   GET  .../gmail/callback?code=&state=           <- Google sends the browser back here; stores the (encrypted) refresh token
//   POST {action:"send", restaurant_id, subject, body} -> sends one plain-text email to that restaurant and logs it
//   POST {action:"disconnect"}                     -> revokes the Google access and forgets it
//
// Every POST needs the user's Supabase login (Authorization: Bearer <access token>) and the user must be on the CRM's
// users list. Secrets (set in Supabase > Edge Functions > Secrets): GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET.
// Deployed with verify_jwt = false because Google's callback carries no Supabase login; every other route checks it here.
import { createClient } from "npm:@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const CLIENT_ID = Deno.env.get("GOOGLE_CLIENT_ID") ?? "";
const CLIENT_SECRET = Deno.env.get("GOOGLE_CLIENT_SECRET") ?? "";
const APP = (Deno.env.get("APP_ORIGIN") ?? "https://phoenix-crm.anusinhsalady.workers.dev").replace(/\/$/, "");
const ALLOWED_ORIGINS = [APP, "http://localhost:8766", "http://127.0.0.1:8766"];
const REDIRECT_URI = `${SUPABASE_URL}/functions/v1/gmail/callback`;
const SCOPES = "openid email https://www.googleapis.com/auth/gmail.send";
const MAX_PER_24H = 60;           // a safety net; the Outreach page suggests far fewer
const db = createClient(SUPABASE_URL, SERVICE_KEY, { auth: { persistSession: false } });

// ---------- small helpers
const enc = new TextEncoder(), dec = new TextDecoder();
const b64 = (bytes: Uint8Array) => btoa(Array.from(bytes, (c) => String.fromCharCode(c)).join(""));
const unb64 = (s: string) => Uint8Array.from(atob(s + "=".repeat((4 - (s.length % 4)) % 4)), (c) => c.charCodeAt(0));
const b64url = (bytes: Uint8Array) => b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const EMAIL = /^[^\s@<>",;:()\[\]\\]+@[^\s@<>",;:()\[\]\\]+\.[a-z]{2,}$/i;

function cors(req: Request): Record<string, string> {
  const o = req.headers.get("origin") ?? "";
  return {
    "Access-Control-Allow-Origin": ALLOWED_ORIGINS.includes(o) ? o : APP,
    "Access-Control-Allow-Headers": "authorization, apikey, content-type, x-client-info",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Vary": "Origin",
  };
}
const json = (req: Request, data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { ...cors(req), "Content-Type": "application/json" } });

async function aesKey(): Promise<CryptoKey> {
  const raw = await crypto.subtle.digest("SHA-256", enc.encode("phoenix-crm-gmail|" + CLIENT_SECRET));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}
async function seal(text: string): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await aesKey(), enc.encode(text)));
  return b64(new Uint8Array([...iv, ...ct]));
}
async function unseal(sealed: string): Promise<string> {
  const all = unb64(sealed);
  return dec.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: all.slice(0, 12) }, await aesKey(), all.slice(12)));
}

// The CRM user behind this request, or null.
async function crmUser(req: Request): Promise<{ id: number; name: string; email: string } | null> {
  const token = (req.headers.get("authorization") ?? "").replace(/^Bearer\s+/i, "");
  if (!token) return null;
  const { data, error } = await db.auth.getUser(token);
  const email = data?.user?.email?.toLowerCase();
  if (error || !email) return null;
  const { data: users } = await db.from("users").select("id,name,email");
  return (users ?? []).find((u) => (u.email ?? "").toLowerCase() === email) ?? null;
}

async function googleToken(params: Record<string, string>) {
  const r = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: CLIENT_ID, client_secret: CLIENT_SECRET, ...params }),
  });
  return { ok: r.ok, data: await r.json().catch(() => ({})) };
}

// RFC 2822 message, plain text, UTF-8 everywhere.
function mime(fromName: string, from: string, to: string, subject: string, body: string): string {
  const word = (s: string) => `=?UTF-8?B?${b64(enc.encode(s))}?=`;
  const text = b64(enc.encode(body.replace(/\r?\n/g, "\r\n"))).replace(/.{76}/g, "$&\r\n");
  const head = [
    `From: ${word(fromName)} <${from}>`, `To: <${to}>`, `Subject: ${word(subject)}`,
    "MIME-Version: 1.0", 'Content-Type: text/plain; charset="UTF-8"', "Content-Transfer-Encoding: base64",
  ];
  return head.join("\r\n") + "\r\n\r\n" + text;
}

// ---------- routes
async function status(req: Request) {
  const me = await crmUser(req);
  if (!me) return json(req, { error: "Sign in to the CRM first." }, 401);
  const { data } = await db.from("gmail_accounts").select("gmail_address,connected_at").eq("user_id", me.id).maybeSingle();
  return json(req, { configured: !!(CLIENT_ID && CLIENT_SECRET), connected: !!data, address: data?.gmail_address ?? null });
}

async function start(req: Request, payload: Record<string, unknown>) {
  const me = await crmUser(req);
  if (!me) return json(req, { error: "Sign in to the CRM first." }, 401);
  if (!CLIENT_ID || !CLIENT_SECRET) return json(req, { error: "Gmail sending isn't set up yet (Google keys missing)." }, 400);
  const returnTo = typeof payload.return_to === "string" && /^(outreach|lead\?id=\d+)$/.test(payload.return_to) ? payload.return_to : "outreach";
  const state = b64url(crypto.getRandomValues(new Uint8Array(24)));
  await db.from("gmail_oauth_states").delete().lt("created_at", new Date(Date.now() - 15 * 60e3).toISOString());
  const { error } = await db.from("gmail_oauth_states").insert({ state, user_id: me.id, return_to: returnTo });
  if (error) return json(req, { error: "Couldn't start the Google sign-in." }, 500);
  const url = "https://accounts.google.com/o/oauth2/v2/auth?" + new URLSearchParams({
    client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, response_type: "code", scope: SCOPES,
    access_type: "offline", prompt: "consent", state, login_hint: me.email,
  });
  return json(req, { url });
}

async function callback(url: URL) {
  const back = (page: string, q: Record<string, string>) =>
    Response.redirect(`${APP}/${page}${page.includes("?") ? "&" : "?"}${new URLSearchParams(q)}`, 302);
  const state = url.searchParams.get("state") ?? "", code = url.searchParams.get("code") ?? "";
  const { data: st } = await db.from("gmail_oauth_states").select("user_id,return_to,created_at").eq("state", state).maybeSingle();
  if (state) await db.from("gmail_oauth_states").delete().eq("state", state);
  if (!st || Date.now() - Date.parse(st.created_at) > 15 * 60e3) return back("outreach", { gmail: "error", why: "expired" });
  if (!code) return back(st.return_to, { gmail: "error", why: url.searchParams.get("error") ?? "cancelled" });
  const { ok, data } = await googleToken({ grant_type: "authorization_code", code, redirect_uri: REDIRECT_URI });
  if (!ok || !data.refresh_token) return back(st.return_to, { gmail: "error", why: "google" });
  if (!String(data.scope ?? "").includes("gmail.send")) return back(st.return_to, { gmail: "error", why: "scope" });
  let address = "";
  try { address = JSON.parse(dec.decode(unb64(String(data.id_token).split(".")[1].replace(/-/g, "+").replace(/_/g, "/")))).email ?? ""; } catch { /* below */ }
  if (!EMAIL.test(address)) return back(st.return_to, { gmail: "error", why: "address" });
  const { error } = await db.from("gmail_accounts").upsert({
    user_id: st.user_id, gmail_address: address, refresh_token: await seal(data.refresh_token), connected_at: new Date().toISOString(),
  });
  return back(st.return_to, error ? { gmail: "error", why: "save" } : { gmail: "connected" });
}

async function send(req: Request, p: Record<string, unknown>) {
  const me = await crmUser(req);
  if (!me) return json(req, { error: "Sign in to the CRM first." }, 401);
  const rid = Number(p.restaurant_id), subject = String(p.subject ?? "").replace(/[\r\n]+/g, " ").trim(), body = String(p.body ?? "");
  if (!Number.isInteger(rid) || rid <= 0) return json(req, { error: "Which restaurant?" }, 400);
  if (!subject || subject.length > 200) return json(req, { error: "The subject is empty or too long." }, 400);
  if (!body.trim() || body.length > 20000) return json(req, { error: "The email is empty or too long." }, 400);
  if (!/Reply "stop"/.test(body)) return json(req, { error: 'Every sales email needs the mailing address and the "Reply stop" line. Set the address on the Outreach page.' }, 400);

  const { data: acct } = await db.from("gmail_accounts").select("gmail_address,refresh_token").eq("user_id", me.id).maybeSingle();
  if (!acct) return json(req, { error: "Connect your Gmail first.", reconnect: true }, 400);
  const { data: r } = await db.from("restaurants").select("id,name,email,do_not_contact,status").eq("id", rid).maybeSingle();
  const to = (r?.email ?? "").trim();
  if (!r) return json(req, { error: "That restaurant doesn't exist." }, 404);
  if (r.do_not_contact) return json(req, { error: `${r.name} is marked "do not contact".` }, 400);
  if (r.status === "Not a Fit") return json(req, { error: `${r.name} is marked Not a Fit.` }, 400);
  if (!EMAIL.test(to)) return json(req, { error: `${r.name} has no usable email address.` }, 400);
  if (/^info/i.test(to)) return json(req, { error: "info@ addresses are skipped: nobody answers them." }, 400);

  const since24h = new Date(Date.now() - 24 * 3600e3).toISOString();
  const { count } = await db.from("activities").select("id", { count: "exact", head: true })
    .eq("user_id", me.id).eq("type", "email").like("body", "%(sent from Gmail)%").gte("created_at", since24h);
  if ((count ?? 0) >= MAX_PER_24H) return json(req, { error: `That's ${MAX_PER_24H} emails in 24 hours. Stop for today so Gmail doesn't flag your account.` }, 429);
  const { count: recent } = await db.from("activities").select("id", { count: "exact", head: true })
    .eq("restaurant_id", rid).eq("type", "email").gte("created_at", new Date(Date.now() - 10 * 60e3).toISOString());
  if ((recent ?? 0) > 0) return json(req, { error: `${r.name} was already emailed in the last 10 minutes.` }, 409);

  let refresh: string;
  try { refresh = await unseal(acct.refresh_token); } catch { refresh = ""; }
  const tok = refresh ? await googleToken({ grant_type: "refresh_token", refresh_token: refresh }) : { ok: false, data: { error: "invalid_grant" } };
  if (!tok.ok) {
    if (tok.data?.error === "invalid_grant") {
      await db.from("gmail_accounts").delete().eq("user_id", me.id);
      return json(req, { error: "Google ended the Gmail connection (password change or access removed). Connect Gmail again.", reconnect: true }, 401);
    }
    return json(req, { error: "Couldn't reach Google. Try again in a minute." }, 502);
  }
  const raw = b64url(enc.encode(mime(me.name, acct.gmail_address, to, subject, body)));
  const g = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", {
    method: "POST", headers: { Authorization: `Bearer ${tok.data.access_token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ raw }),
  });
  if (!g.ok) {
    const why = (await g.json().catch(() => ({})))?.error?.message ?? `HTTP ${g.status}`;
    return json(req, { error: `Gmail refused to send it: ${why}` }, 502);
  }
  // Logged like a hand-logged email, so the timeline, "Contacted" status and last-contact date all update.
  const { error } = await db.from("activities").insert({ restaurant_id: rid, user_id: me.id, type: "email", body: `Emailed ${to} (sent from Gmail): ${subject}` });
  return json(req, { ok: true, to, from: acct.gmail_address, logged: !error });
}

async function disconnect(req: Request) {
  const me = await crmUser(req);
  if (!me) return json(req, { error: "Sign in to the CRM first." }, 401);
  const { data: acct } = await db.from("gmail_accounts").select("refresh_token").eq("user_id", me.id).maybeSingle();
  if (acct) {
    try { await fetch("https://oauth2.googleapis.com/revoke?token=" + encodeURIComponent(await unseal(acct.refresh_token)), { method: "POST" }); } catch { /* forget it anyway */ }
    await db.from("gmail_accounts").delete().eq("user_id", me.id);
  }
  return json(req, { ok: true });
}

Deno.serve(async (req) => {
  const url = new URL(req.url);
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors(req) });
  try {
    if (req.method === "GET" && url.pathname.endsWith("/callback")) return await callback(url);
    if (req.method !== "POST") return json(req, { error: "Not found" }, 404);
    const p = await req.json().catch(() => ({}));
    switch (p.action) {
      case "status": return await status(req);
      case "start": return await start(req, p);
      case "send": return await send(req, p);
      case "disconnect": return await disconnect(req);
      default: return json(req, { error: "Unknown action" }, 400);
    }
  } catch (e) {
    console.error(e);
    return json(req, { error: "Something went wrong on the server." }, 500);
  }
});
