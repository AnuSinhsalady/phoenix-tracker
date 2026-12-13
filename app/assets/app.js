// Phoenix POS CRM: shared code for every page (Bootstrap 6, no build step).
// Talks to Supabase with the publishable key; the database's rules decide what the signed-in person may do.
// Each page waits for `ready` (signed in + data loaded), then draws itself.

// Bootstrap 6 ships as an ES module with no window.bootstrap global: import classes from the same CDN file.
const BS_URL = "https://cdn.jsdelivr.net/npm/bootstrap@6.0.0-alpha.2/dist/js/bootstrap.bundle.min.js";
const sb = supabase.createClient(CRM_CONFIG.url, CRM_CONFIG.key);
const CENTER = [36.1515, -115.1514];   // E Oakey Blvd / Las Vegas Blvd S, for "closest first"
const STATUSES = ["New", "Contacted", "Interested", "Demo Booked", "Won", "Lost", "Not a Fit"];
const D = { users: [], leads: [], allLeads: [], me: null, email: "" };

// Dark is the default, like the Phoenix POS app. The moon button switches and remembers the choice.
document.documentElement.dataset.bsTheme = localStorage.getItem("px-theme") || "dark";
// "All Leads / My Leads" switch. Pages with data-scope="off" (one restaurant) ignore it.
const SCOPE = localStorage.getItem("px-scope") || "all";
// ?embed=1: the restaurant page shown inside the Leads split view. No top bar or dock; it tells the list about changes.
const EMBED = new URLSearchParams(location.search).has("embed") && window.parent !== window;
if (EMBED) document.body.classList.add("px-embed");
function tellParent(msg) { if (EMBED) window.parent.postMessage(msg, location.origin); }

const STATUS_COLORS = {
  "New": "secondary", "Contacted": "info", "Interested": "primary", "Demo Booked": "warning",
  "Won": "success", "Lost": "danger", "Not a Fit": "inverse",
};
const MSG_COLORS = {
  "Queued": "secondary", "Sent": "secondary", "Delivered": "info", "Opened": "primary", "Clicked": "primary",
  "Replied": "success", "Bounced": "danger", "Unsubscribed": "inverse",
};
const ACT_ICONS = {
  email: "envelope", sms: "chat-dots", call: "telephone", note: "sticky", status: "flag", import: "box-arrow-in-down",
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function statusBadge(s) { return `<span class="badge badge-subtle theme-${STATUS_COLORS[s] || "secondary"}">${esc(s)}</span>`; }
function msgBadge(s) { return `<span class="badge badge-subtle theme-${MSG_COLORS[s] || "secondary"}">${esc(s)}</span>`; }
function chIcon(ch) { return ch === "sms" ? '<i class="bi bi-chat-dots" title="Text"></i>' : '<i class="bi bi-envelope" title="Email"></i>'; }
function userName(id) { return D.users.find(u => u.id === id)?.name || ""; }
function fmt(t) {
  if (!t) return "";
  const d = new Date(t);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + " " +
    d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}
function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
function ago(t) {
  if (!t) return "—";
  const days = Math.round((startOfDay(new Date()) - startOfDay(t)) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}
// "Overdue", "Today 2:00 PM", "Tomorrow 9:00 AM", "Fri Dec 12 9:00 AM"
function dueLabel(t) {
  const d = new Date(t), days = Math.round((startOfDay(d) - startOfDay(new Date())) / 86400000);
  const time = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  if (d < new Date() ) return `<span class="fg-danger fw-semibold">Overdue</span> <span class="fg-secondary">· ${fmt(t)}</span>`;
  if (days === 0) return `<span class="fg-warning fw-semibold">Today</span> ${time}`;
  if (days === 1) return `Tomorrow ${time}`;
  return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }) + " " + time;
}
function pct(a, b) { return b ? Math.round((a / b) * 100) : 0; }
function metersBetween(lat1, lng1, lat2, lng2) {
  const r = Math.PI / 180, a = Math.sin((lat2 - lat1) * r / 2) ** 2 +
    Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin((lng2 - lng1) * r / 2) ** 2;
  return 12742000 * Math.asin(Math.sqrt(a));
}

// Runs a Supabase query and throws its error, so one try/catch per page covers everything.
async function must(query) {
  const { data, error, count } = await query;
  if (error) throw error;
  return count !== null && count !== undefined && data === null ? count : data;
}

function toast(text, kind = "") {
  let box = document.getElementById("toasts");
  if (!box) {
    box = document.createElement("div");
    box.id = "toasts";
    box.className = "toast-container position-fixed bottom-0 end-0 p-5";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = "toast" + (kind ? ` theme-${kind}` : "");
  el.setAttribute("role", "status");
  el.innerHTML = `<div class="d-flex align-items-center"><div class="toast-body">${esc(text)}</div>
    <button type="button" class="btn-close me-3 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>`;
  box.appendChild(el);
  // If the Bootstrap file can't load (CDN down), still show the message instead of losing it silently.
  import(BS_URL).then(({ Toast }) => new Toast(el, { delay: kind === "danger" ? 8000 : 3500 }).show())
    .catch(() => { el.classList.add("show"); setTimeout(() => el.remove(), 8000); });
  el.addEventListener("hidden.bs.toast", () => el.remove());
}
function fail(err) {
  console.error(err);
  toast("Couldn't save or load: " + (err?.message || err), "danger");
}

// Whole-page message (signed in but not on the team, or the database can't be reached).
function stopWith(title, html) {
  document.body.classList.remove("px-loading");
  document.querySelector("main").innerHTML = `<div class="card mx-auto mt-12" style="max-width:34rem"><div class="card-body gap-3">
    <h1 class="fs-xl mb-0">${esc(title)}</h1><div>${html}</div>
    <div><button class="btn-outline theme-secondary btn-sm" onclick="signOut()"><i class="bi bi-box-arrow-right"></i> Sign out</button></div></div></div>`;
}
// window.top: inside the Leads split panel, the sign-in page must replace the whole window, not load inside the panel.
async function signOut() { await sb.auth.signOut(); window.top.location.replace("login.html"); }

// All restaurants, fetched in parallel pages of 1,000 (the most Supabase returns per request).
const LEAD_COLS = "id,name,phone,email,cuisine,address,city,zip,website,found_on,status,assigned_to,do_not_contact,sms_consent_at,last_contact_at,lat,lng," +
  "license_no,license_source,license_status,licensed_on,licensed_on_estimated,owner_first,owner_names,owner_license_status,email_quality,website_status";
async function loadLeads() {
  const total = await must(sb.from("restaurants").select("id", { count: "exact", head: true }));
  const pages = await Promise.all([...Array(Math.ceil(total / 1000)).keys()].map(i =>
    must(sb.from("restaurants").select(LEAD_COLS).order("id").range(i * 1000, i * 1000 + 999))));
  return pages.flat().map(toLead);
}
function toLead(r) {
  return {
    ...r, assigned: userName(r.assigned_to), last_contact: r.last_contact_at, sms_consent: r.sms_consent_at,
    distance_m: r.lat == null ? Infinity : metersBetween(CENTER[0], CENTER[1], r.lat, r.lng),
    license_age: licenseAge(r.licensed_on),
  };
}

// Business licenses (crm/import_licenses.py): a new license means a new business or new owners.
// City of Las Vegas months are estimated from the license number; Clark County months are exact.
function licenseAge(day) {   // whole months since licensed, or null
  if (!day) return null;
  const [y, m] = day.split("-").map(Number), now = new Date();
  return (now.getFullYear() - y) * 12 + now.getMonth() + 1 - m;
}
function licenseMonth(r) {
  if (!r.licensed_on) return "";
  const [y, m] = r.licensed_on.split("-").map(Number);
  return (r.licensed_on_estimated ? "~" : "") + new Date(y, m - 1, 15).toLocaleDateString("en-US", { month: "short", year: "numeric" });
}
function isOpeningSoon(r) { return r.license_status === "Pending"; }
function newBadge(r) {
  if (isOpeningSoon(r)) return `<span class="badge badge-subtle theme-warning" title="License applied for ${licenseMonth(r)}: probably not open yet">Opening soon</span>`;
  if (r.license_age !== null && r.license_age < 12)
    return `<span class="badge badge-subtle theme-success" title="Licensed ${licenseMonth(r)} (${esc(r.license_source)}): new business or new owners">New · ${licenseMonth(r)}</span>`;
  return "";
}

// How long has this restaurant been open? Drives the age badge and which first email is right on the Outreach page.
// Only a license from the last 12 months (or a pending one) counts as "new": no license date is treated as established,
// so we never say "congrats on opening" to a restaurant that's been around for years.
function ageInfo(r) {
  const m = licenseAge(r.licensed_on);
  if (isOpeningSoon(r)) return { isNew: true, tone: "warning", label: "Opening soon", detail: "The license is still pending: probably not open yet." };
  if (m !== null && m < 12) return { isNew: true, tone: "success", label: `New · ${licenseMonth(r)}`,
    detail: `Licensed ${licenseMonth(r)}, ${m < 0 ? "a date still to come" : m === 0 ? "this month" : m + (m === 1 ? " month" : " months") + " ago"}.` };
  if (m !== null) { const y = Math.floor(m / 12); return { isNew: false, tone: "secondary", label: `Open ~${y} yr${y === 1 ? "" : "s"}`, detail: `Licensed ${licenseMonth(r)}.` }; }
  if (r.license_no) return { isNew: false, tone: "secondary", label: "Open 7+ yrs", detail: "Its business license dates from before 2019." };
  return { isNew: false, tone: "secondary", label: "Age unknown", detail: "No license date found, so it's treated as an established restaurant." };
}
function ageBadge(r) { const a = ageInfo(r); return `<span class="badge badge-subtle theme-${a.tone}" title="${esc(a.detail)}"><i class="bi bi-calendar-check"></i> ${esc(a.label)}</span>`; }
// The first email that fits: congrats only for a new restaurant, the plain intro for everyone else.
function autoTemplateKey(r) { return ageInfo(r).isNew ? "new" : "intro"; }

// Email: sent by hand from each person's own Gmail (the Outreach page and each restaurant's page).
// Templates use {restaurant}, {street} and {my name}; edits are saved in this browser.
const EMAIL_TEMPLATES = {
  new: { label: "1. New restaurant: congrats + intro", subject: "{restaurant} register",
    body: "Hi {restaurant} team,\n\nSaw you're opening on {street}. Congrats.\n\nPicking a register is usually one of the last things sorted before opening. Phoenix POS is an iPad register made for independents: floor plans, kiosk ordering and fast checkout, free for 30 days.\n\nWorth a look? I can send a 2-minute video, or stop by with an iPad.\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
  intro: { label: "1. Established restaurant: intro", subject: "{restaurant} checkout",
    body: "Hi {restaurant} team,\n\nIf checkout ever bogs down on a busy Friday night, that's what Phoenix POS is built to fix. It's an iPad register for independent restaurants with floor plans, kiosk ordering and fast payment, free for 30 days.\n\nOpen to a 15-minute look, in person or on video?\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
  follow: { label: "2. Follow-up (day 4): kiosk ordering", subject: "kiosk ordering",
    body: "Hi {restaurant} team,\n\nOne thing I left out: guests can order and pay at a kiosk, so your counter staff can focus on the food. Want the 2-minute video?\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
  floor: { label: "3. Follow-up (day 10): floor plan", subject: "floor plan",
    body: "Hi {restaurant} team,\n\nServers can see which tables are open or waiting on the check at a glance. I can set up a demo iPad with your own menu on it so you can see it. Interested?\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
  breakup: { label: "4. Last note (day 17)", subject: "closing the loop",
    body: "Hi {restaurant} team,\n\nI'll stop here so I don't clog your inbox. If a new register comes up later, I'm at getphoenixpos.com. Good luck with {restaurant}.\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
  demo: { label: "Book a demo", subject: "15-minute demo for {restaurant}?",
    body: "Would a quick 15-minute demo this week work? I can come by or do it over video.\n\n{my name}\nPhoenix POS · getphoenixpos.com" },
};
function emailTemplate(key) {
  try { const saved = JSON.parse(localStorage.getItem("px-tpl-" + key) || "null"); if (saved?.subject !== undefined) return saved; } catch {}
  return { subject: EMAIL_TEMPLATES[key].subject, body: EMAIL_TEMPLATES[key].body };
}
function fillEmail(text, r) {
  const street = (r.address || "").split(",")[0].trim();
  return text
    .replace(/Hi \{restaurant\} team,/g, () => r.owner_first ? `Hi ${r.owner_first},` : "Hi {restaurant} team,")   // "Hi Maria," when the city license names the owner
    .replace(/ (at|on) \{street\}/g, (_, w) => street ? ` ${w} ${street}` : "")      // "at {street}" disappears when there's no address
    .replaceAll("{street}", street).replaceAll("{restaurant}", r.name || "").replaceAll("{my name}", D.me?.name || "");
}
// The law on sales emails (CAN-SPAM) needs a real postal address and a way to say no in every email.
// The business address printed under every sales email. Change it on the Outreach page; this is the default.
const DEFAULT_MAIL_ADDRESS = "Phoenix POS, 558 East Oakey Blvd, Las Vegas, NV 89104";
function mailAddress() { return (localStorage.getItem("px-mail-address") ?? DEFAULT_MAIL_ADDRESS).trim(); }
function mailFooter() {
  const a = mailAddress();
  return a ? `\n\n--\n${a}\nNot interested? Reply "stop" and I won't email you again.` : "";
}
// Opens a ready-to-send draft in the signed-in person's own Gmail account (from the CRM's user list).
function gmailLink(to, subject, body) {
  const q = new URLSearchParams({ authuser: D.me?.email || "", view: "cm", fs: "1", to: to || "", su: subject, body });
  return "https://mail.google.com/mail/?" + q.toString().replace(/\+/g, "%20");
}
// Sending straight from the CRM through the user's own Gmail (Supabase Edge Function "gmail", supabase/functions/gmail).
async function gmailApi(action, payload = {}) {
  const { data: { session } } = await sb.auth.getSession();
  const r = await fetch(`${CRM_CONFIG.url}/functions/v1/gmail`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${session?.access_token || ""}`, apikey: CRM_CONFIG.key },
    body: JSON.stringify({ action, ...payload }),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(data.error || `Gmail: error ${r.status}`); e.reconnect = !!data.reconnect; throw e; }
  return data;
}
// Google's sign-in can't run inside the split-view panel, so it takes over the whole window and comes back after.
async function connectGmail(returnTo) {
  try { const { url } = await gmailApi("start", { return_to: returnTo }); window.top.location.href = url; } catch (err) { fail(err); }
}
async function disconnectGmail() {
  try { await gmailApi("disconnect"); toast("Gmail disconnected"); } catch (err) { fail(err); }
}
// After Google sends the browser back: say how it went, then tidy the address bar.
function gmailReturnNotice() {
  const q = new URLSearchParams(location.search), g = q.get("gmail");
  if (!g) return;
  const why = { expired: "the sign-in took too long, try again", scope: 'the "Send email on your behalf" box was left unticked',
    access_denied: "access was declined", cancelled: "it was cancelled", google: "Google didn't finish the sign-in" }[q.get("why")] || "something went wrong";
  if (g === "connected") toast("Gmail connected: you can send from the CRM now.");
  else toast(`Gmail wasn't connected: ${why}.`, "danger");
  q.delete("gmail"); q.delete("why");
  history.replaceState(null, "", location.pathname + (q.toString() ? "?" + q : ""));
}

const ready = (async () => {
  if (CRM_CONFIG.key.startsWith("PASTE_")) {
    stopWith("Almost there", "The Supabase publishable key isn't set yet. Put it in <code>app/assets/config.js</code>.");
    return new Promise(() => {});
  }
  const { data: { session } } = await sb.auth.getSession();
  if (!session) {
    if (EMBED) { window.top.location.replace("login.html?next=leads.html"); return new Promise(() => {}); }
    const here = location.pathname.split("/").pop() + location.search;
    location.replace("login.html?next=" + encodeURIComponent(here));
    return new Promise(() => {});
  }
  D.email = session.user.email || "";
  D.users = await must(sb.from("users").select("id,name,email").order("id"));
  D.me = D.users.find(u => u.email && u.email.toLowerCase() === D.email.toLowerCase());
  layout();
  if (!D.me) {
    stopWith("Not on the team list yet", `You're signed in as <strong>${esc(D.email)}</strong>, but that email isn't in the CRM's
      users table, so the database shows you nothing. Ask Anu to add it.`);
    return new Promise(() => {});
  }
  if (document.body.dataset.leads !== "off") {
    D.allLeads = D.leads = await loadLeads();
    if (SCOPE === "mine" && document.body.dataset.scope !== "off") D.leads = D.allLeads.filter(l => l.assigned_to === D.me.id);
  }
  document.body.classList.remove("px-loading");
})().catch(err => {
  console.error(err);
  stopWith("Couldn't reach the database", `<p>${esc(err?.message || err)}</p><p class="fg-secondary small mb-0">If this keeps happening,
    the free Supabase project may be paused after a week without use: open it at supabase.com and press Restore.</p>`);
  return new Promise(() => {});
});

// Top bar + floating bottom tab bar, laid out like the Phoenix POS app. <body data-page="leads"> marks the active tab.
function layout() {
  if (EMBED) return;
  const page = document.body.dataset.page;
  const tabs = [
    ["index.html", "dashboard", "speedometer2", "Dashboard"],
    ["leads.html", "leads", "shop", "Leads"],
    ["outreach.html", "outreach", "send", "Outreach"],
    ["import.html", "import", "upload", "Import"],
  ];
  const dark = document.documentElement.dataset.bsTheme === "dark";
  const who = D.me?.name || D.email;
  const top = document.createElement("header");
  top.className = "px-topbar";
  top.innerHTML = `
    <a class="px-brand" href="index.html"><span class="px-logo" aria-hidden="true"><i class="bi bi-fire"></i></span>
      <span>Phoenix POS <small>CRM</small></span></a>
    <div class="px-seg" role="group" aria-label="Which leads">
      <button type="button" data-scope="all" class="${SCOPE === "all" ? "active" : ""}">All Leads</button>
      <button type="button" data-scope="mine" class="${SCOPE === "mine" ? "active" : ""}">My Leads</button>
    </div>
    <div class="px-right">
      <span class="px-chip"><i class="bi bi-person-circle"></i> ${esc(who)}</span>
      <button type="button" class="px-iconbtn" id="themeBtn" aria-label="Switch to ${dark ? "light" : "dark"} mode">
        <i class="bi bi-${dark ? "moon" : "sun"}"></i></button>
    </div>`;
  const dock = document.createElement("nav");
  dock.className = "px-dock";
  dock.setAttribute("aria-label", "Main");
  dock.innerHTML = tabs.map(([href, key, icon, label]) =>
    `<a href="${href}" class="${key === page ? "active" : ""}" ${key === page ? 'aria-current="page"' : ""}><i class="bi bi-${icon}"></i>${label}</a>`).join("") +
    `<button type="button" data-bs-toggle="menu" data-bs-placement="top-end" aria-expanded="false"><i class="bi bi-three-dots"></i>More</button>
     <div class="menu">
       <h6 class="menu-header">Signed in as ${esc(who)}</h6>
       <a class="menu-item" href="#" id="pwItem"><i class="bi bi-key"></i> Change password</a>
       <hr class="menu-divider">
       <a class="menu-item" href="#" id="outItem"><i class="bi bi-box-arrow-right"></i> Sign out</a>
     </div>`;
  document.body.prepend(top);
  document.body.appendChild(dock);
  document.body.insertAdjacentHTML("beforeend", `
    <dialog class="dialog" id="pwDialog" aria-labelledby="pwTitle"><form id="pwForm">
      <div class="dialog-header"><h5 class="dialog-title" id="pwTitle">Change your password</h5>
        <button type="button" class="btn-close" data-bs-dismiss="dialog" aria-label="Close"></button></div>
      <div class="dialog-body">
        <div class="form-field mb-3"><label class="form-label" for="pw1">New password</label>
          <input class="form-control" type="password" id="pw1" minlength="10" autocomplete="new-password" required></div>
        <div class="form-field"><label class="form-label" for="pw2">Type it again</label>
          <input class="form-control" type="password" id="pw2" minlength="10" autocomplete="new-password" required></div>
        <div class="form-text">At least 10 characters.</div>
      </div>
      <div class="dialog-footer"><button type="button" class="btn-solid theme-secondary" data-bs-dismiss="dialog">Cancel</button>
        <button type="submit" class="btn-solid theme-primary">Save password</button></div>
    </form></dialog>`);
  top.querySelectorAll("[data-scope]").forEach(b => b.onclick = () => {
    localStorage.setItem("px-scope", b.dataset.scope);
    location.reload();
  });
  top.querySelector("#themeBtn").onclick = () => {
    localStorage.setItem("px-theme", dark ? "light" : "dark");
    location.reload();
  };
  document.getElementById("outItem").onclick = e => { e.preventDefault(); signOut(); };
  const pw = document.getElementById("pwDialog");
  document.getElementById("pwItem").onclick = e => { e.preventDefault(); dialog(pw, "show"); };
  document.getElementById("pwForm").onsubmit = async e => {
    e.preventDefault();
    const a = document.getElementById("pw1").value, b = document.getElementById("pw2").value;
    if (a !== b) return toast("The two passwords don't match", "danger");
    const { error } = await sb.auth.updateUser({ password: a });
    if (error) return toast(error.message, "danger");
    dialog(pw, "hide"); e.target.reset(); toast("Password changed");
  };
}

// TomTom gives hours as "2026-12-07 13:00-22:00; 2026-12-08 ..." for the next 7 days: show "Mon 1 PM–10 PM".
function fmtHours(h) {
  const parts = (h || "").split(";").map(s => s.trim()).filter(Boolean);
  const re = /^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})-(\d{2}):(\d{2})$/;
  if (!parts.length || !parts.every(p => re.test(p))) return esc(h);
  const t = (hh, mm) => {
    const n = +hh % 24, ap = n < 12 ? "AM" : "PM", h12 = n % 12 || 12;
    return h12 + (mm !== "00" ? ":" + mm : "") + " " + ap;
  };
  const byDay = {};
  parts.forEach(p => {
    const [, date, h1, m1, h2, m2] = p.match(re);
    const day = new Date(date + "T12:00").toLocaleDateString("en-US", { weekday: "short" });
    (byDay[day] = byDay[day] || []).push(`${t(h1, m1)}–${t(h2, m2)}`);
  });
  return ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d =>
    `<div class="d-flex justify-content-between"><span>${d}</span><span>${byDay[d] ? byDay[d].join(", ") : `<span class="fg-secondary">${Object.keys(byDay).length >= 4 ? "Closed" : "?"}</span>`}</span></div>`).join("");
}

// Open or close a Bootstrap <dialog> from code.
function dialog(el, action) { return import(BS_URL).then(({ Dialog }) => Dialog.getOrCreateInstance(el)[action]()); }

// Clickable table rows (tr data-href).
function linkRows(root = document) {
  root.querySelectorAll("tr[data-href]").forEach(tr => tr.onclick = () => location.href = tr.dataset.href);
}
