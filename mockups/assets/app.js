// Bootstrap 6 ships as an ES module with no window.bootstrap global: import classes from the same CDN file.
const BS_URL = "https://cdn.jsdelivr.net/npm/bootstrap@6.0.0-alpha.2/dist/js/bootstrap.bundle.min.js";

// Shared helpers for the Phoenix POS CRM mockups (Bootstrap 6, no build step).
const D = window.CRM;
const NOW = new Date(D.generated);
const ME = "Victor";   // the signed-in user in the mockup

// Dark is the default, like the Phoenix POS app. The moon button switches and remembers the choice.
document.documentElement.dataset.bsTheme = localStorage.getItem("px-theme") || "dark";

// "All Leads / My Leads" switch in the top bar. Pages with data-scope="off" (one restaurant, import) ignore it.
const SCOPE = localStorage.getItem("px-scope") || "all";
D.allLeads = D.leads;
if (SCOPE === "mine" && !document.body.dataset.scope) {
  const mine = new Set(D.leads.filter(l => l.assigned === ME).map(l => l.id));
  D.leads = D.leads.filter(l => mine.has(l.id));
  D.messages = D.messages.filter(m => mine.has(m.lead_id));
  D.activities = D.activities.filter(a => mine.has(a.lead_id));
}

const STATUS_COLORS = {
  "New": "secondary", "Contacted": "info", "Interested": "primary", "Demo Booked": "warning",
  "Won": "success", "Lost": "danger", "Not a Fit": "inverse",
};
const MSG_COLORS = {
  "Sent": "secondary", "Delivered": "info", "Opened": "primary", "Clicked": "primary",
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
function lead(id) { return D.allLeads.find(l => l.id === Number(id)); }
function fmt(t) {
  if (!t) return "";
  const d = new Date(t);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + " " +
    d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}
function ago(t) {
  if (!t) return "—";
  const days = Math.floor((NOW - new Date(t)) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}
function pct(a, b) { return b ? Math.round((a / b) * 100) : 0; }

function toast(text) {
  let box = document.getElementById("toasts");
  if (!box) {
    box = document.createElement("div");
    box.id = "toasts";
    box.className = "toast-container position-fixed bottom-0 end-0 p-5";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = "toast";
  el.setAttribute("role", "status");
  el.innerHTML = `<div class="d-flex align-items-center"><div class="toast-body">${esc(text)}</div>
    <button type="button" class="btn-close me-3 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>`;
  box.appendChild(el);
  import(BS_URL).then(({ Toast }) => new Toast(el, { delay: 3500 }).show());
}

// Top bar + floating bottom tab bar, laid out like the Phoenix POS app. <body data-page="leads"> marks the active tab.
function layout() {
  const page = document.body.dataset.page;
  const tabs = [
    ["index.html", "dashboard", "speedometer2", "Dashboard"],
    ["leads.html", "leads", "shop", "Leads"],
    ["outreach.html", "outreach", "send", "Outreach"],
    ["import.html", "import", "upload", "Import"],
  ];
  const dark = document.documentElement.dataset.bsTheme === "dark";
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
      <span class="px-chip warn" title="Restaurants are real (from our map sweep); statuses, emails, messages and activity are made up. Nothing is sent.">
        <i class="bi bi-exclamation-triangle"></i> Mockup · sample data</span>
      <span class="px-chip"><i class="bi bi-person-circle"></i> ${ME}</span>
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
       <h6 class="menu-header">Signed in as ${ME}</h6>
       <a class="menu-item" href="#" onclick="toast('Mockup: settings are not built yet'); return false;"><i class="bi bi-gear"></i> Settings</a>
       <a class="menu-item" href="#" onclick="toast('Mockup: templates are not built yet'); return false;"><i class="bi bi-file-text"></i> Email & text templates</a>
       <hr class="menu-divider">
       <a class="menu-item" href="#" onclick="toast('Mockup: nobody is really signed in'); return false;"><i class="bi bi-box-arrow-right"></i> Sign out</a>
     </div>`;
  document.body.prepend(top);
  document.body.appendChild(dock);
  top.querySelectorAll("[data-scope]").forEach(b => b.onclick = () => {
    localStorage.setItem("px-scope", b.dataset.scope);
    location.reload();
  });
  top.querySelector("#themeBtn").onclick = () => {
    localStorage.setItem("px-theme", dark ? "light" : "dark");
    location.reload();
  };
}
document.addEventListener("DOMContentLoaded", layout);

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
