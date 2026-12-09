// Shared helpers for the Phoenix POS CRM mockups (Bootstrap 5, no build step).
const D = window.CRM;
const NOW = new Date(D.generated);

const STATUS_COLORS = {
  "New": "secondary", "Contacted": "info", "Interested": "primary", "Demo Booked": "warning",
  "Won": "success", "Lost": "danger", "Not a Fit": "dark",
};
const MSG_COLORS = {
  "Sent": "secondary", "Delivered": "info", "Opened": "primary", "Clicked": "primary",
  "Replied": "success", "Bounced": "danger", "Unsubscribed": "dark",
};
const ACT_ICONS = {
  email: "envelope", sms: "chat-dots", call: "telephone", note: "sticky", status: "flag", import: "box-arrow-in-down",
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function statusBadge(s) { return `<span class="badge text-bg-${STATUS_COLORS[s] || "secondary"}">${esc(s)}</span>`; }
function msgBadge(s) { return `<span class="badge text-bg-${MSG_COLORS[s] || "secondary"}">${esc(s)}</span>`; }
function chIcon(ch) { return ch === "sms" ? '<i class="bi bi-chat-dots" title="Text"></i>' : '<i class="bi bi-envelope" title="Email"></i>'; }
function lead(id) { return D.leads.find(l => l.id === Number(id)); }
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
    box.className = "toast-container position-fixed bottom-0 end-0 p-3";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = "toast align-items-center text-bg-dark border-0";
  el.innerHTML = `<div class="d-flex"><div class="toast-body">${esc(text)}</div>
    <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
  box.appendChild(el);
  new bootstrap.Toast(el, { delay: 3500 }).show();
}

// Navbar + sample-data banner on every page. <body data-page="leads"> marks the active link.
function layout() {
  const page = document.body.dataset.page;
  const links = [
    ["index.html", "dashboard", "speedometer2", "Dashboard"],
    ["leads.html", "leads", "shop", "Leads"],
    ["outreach.html", "outreach", "send", "Outreach"],
    ["import.html", "import", "upload", "Import"],
  ];
  const nav = document.createElement("nav");
  nav.className = "navbar navbar-expand-md navbar-dark bg-dark";
  nav.innerHTML = `<div class="container-fluid">
    <a class="navbar-brand fw-semibold" href="index.html"><i class="bi bi-fire text-warning"></i> Phoenix POS <span class="fw-light">CRM</span></a>
    <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#nav"><span class="navbar-toggler-icon"></span></button>
    <div class="collapse navbar-collapse" id="nav">
      <ul class="navbar-nav me-auto">${links.map(([href, key, icon, label]) =>
        `<li class="nav-item"><a class="nav-link ${key === page ? "active" : ""}" href="${href}"><i class="bi bi-${icon}"></i> ${label}</a></li>`).join("")}
      </ul>
      <span class="navbar-text small"><i class="bi bi-person-circle"></i> Signed in as Victor</span>
    </div></div>`;
  const banner = document.createElement("div");
  banner.className = "alert alert-warning rounded-0 py-1 mb-0 small text-center";
  banner.innerHTML = '<i class="bi bi-cone-striped"></i> <strong>Mockup.</strong> Restaurants are real (from our map sweep); statuses, emails, messages and activity are made up. Nothing is sent.';
  document.body.prepend(banner);
  document.body.prepend(nav);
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
    `<div class="d-flex justify-content-between"><span>${d}</span><span>${byDay[d] ? byDay[d].join(", ") : `<span class="text-muted">${Object.keys(byDay).length >= 4 ? "Closed" : "?"}</span>`}</span></div>`).join("");
}
