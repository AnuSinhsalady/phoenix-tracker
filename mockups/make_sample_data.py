"""Builds mockups/assets/data.js: real restaurants from data/leads.db + made-up sales activity.

Run: .venv\\Scripts\\python.exe mockups\\make_sample_data.py
Statuses, emails, messages and activity are SAMPLE data for the mockup only.
"""
import json
import random
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from phoenix_leads.geo import haversine_m  # noqa: E402
from phoenix_leads.merge import build_leads  # noqa: E402

random.seed(7)
NOW = datetime(2026, 12, 8, 15, 0)
CENTER = (36.1515, -115.1514)   # E Oakey Blvd / Las Vegas Blvd S
USERS = ["Victor", "Anu"]
STATUSES = [("New", 62), ("Contacted", 22), ("Interested", 5), ("Demo Booked", 3), ("Won", 2), ("Lost", 3), ("Not a Fit", 3)]
CAMPAIGNS = [
    {"id": "c1", "name": "Intro email: Downtown & Arts District", "channel": "email", "started": "2026-11-18"},
    {"id": "c2", "name": "Intro email: East Las Vegas", "channel": "email", "started": "2026-11-25"},
    {"id": "c3", "name": "Follow-up text (opted-in only)", "channel": "sms", "started": "2026-12-01"},
]
SUBJECTS = ["A faster iPad POS for {name}", "Quick question about your checkout at {name}", "Free trial: Phoenix POS for {name}"]
SMS = ["Hi {name}, thanks for replying! Here's the Phoenix POS free trial link. Reply STOP to opt out.",
       "Hi {name}, still up for a 15-min POS demo this week? Reply STOP to opt out."]

db = sqlite3.connect(ROOT / "data" / "leads.db")
db.row_factory = sqlite3.Row
rows = db.execute("select * from places where category='restaurants'").fetchall()
pos = {(r["source"], r["source_id"]): (r["lat"], r["lng"]) for r in rows}
leads = []
for l in build_leads(rows):
    if l.chain or not l.phone or not l.address:
        continue
    key = ("tomtom", l.tomtom_id) if l.tomtom_id else ("geoapify", l.geoapify_id)
    if key in pos:
        leads.append((haversine_m(*CENTER, *pos[key]), l))
leads.sort(key=lambda x: x[0])
picked = leads[:120] + random.sample(leads[120:], 180)


def ts(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def slug(name):
    return re.sub(r"[^a-z0-9]+", "", name.lower())[:18] or "restaurant"


out_leads, messages, activities = [], [], []
for i, (dist, l) in enumerate(picked, 1):
    status = random.choices([s for s, _ in STATUSES], [w for _, w in STATUSES])[0]
    lead = {
        "id": i, "name": l.name, "phone": l.phone, "email": f"contact@{slug(l.name)}.example",
        "cuisine": l.cuisine, "address": l.address, "city": l.city or "Las Vegas", "zip": l.zip,
        "website": l.website, "hours": l.hours, "found_on": l.found_on, "distance_m": round(dist),
        "status": status, "assigned": random.choice(USERS) if status != "New" or random.random() < .3 else "",
        "sms_consent": "", "do_not_contact": False, "last_contact": "", "next_step": "", "first_seen": l.first_seen,
    }
    if status != "New":
        t = NOW - timedelta(days=random.randint(8, 21), hours=random.randint(0, 8))
        camp = "c1" if dist < 2500 else "c2"
        steps = {"Contacted": 1, "Interested": 2, "Demo Booked": 3, "Won": 4, "Lost": 2, "Not a Fit": 1}[status]
        replied = status in ("Interested", "Demo Booked", "Won", "Lost")
        for n in range(steps):
            if t > NOW - timedelta(hours=3):
                break
            ch = "email"
            if n > 0 and replied and random.random() < .6:
                lead["sms_consent"] = lead["sms_consent"] or ts(t - timedelta(hours=2))
            if lead["sms_consent"] and n > 0:
                ch = "sms"
            m = {"id": len(messages) + 1, "lead_id": i, "channel": ch, "campaign": camp if ch == "email" else "c3",
                 "to": lead["email"] if ch == "email" else lead["phone"], "by": lead["assigned"] or "Victor",
                 "subject": random.choice(SUBJECTS).format(name=l.name) if ch == "email" else "",
                 "preview": random.choice(SMS).format(name=l.name) if ch == "sms" else
                 "Hi! I'm reaching out from Phoenix POS, an iPad point-of-sale built for independent restaurants...",
                 "sent": ts(t), "delivered": "", "opened": "", "clicked": "", "replied": "", "status": "Sent"}
            r = random.random()
            if ch == "email" and r < .05:
                m["status"] = "Bounced"
            else:
                m["delivered"], m["status"] = ts(t + timedelta(minutes=1)), "Delivered"
                if ch == "email" and (replied or r < .45):
                    m["opened"], m["status"] = ts(t + timedelta(hours=random.randint(1, 30))), "Opened"
                    if random.random() < .25:
                        m["clicked"], m["status"] = ts(t + timedelta(hours=random.randint(31, 40))), "Clicked"
                if (replied and n == 0) or (ch == "sms" and random.random() < .5):
                    m["replied"], m["status"] = ts(t + timedelta(hours=random.randint(41, 60))), "Replied"
                elif status == "Not a Fit" and random.random() < .5:
                    m["status"], lead["do_not_contact"] = "Unsubscribed", True
            for k in ("delivered", "opened", "clicked", "replied"):   # nothing may happen after "now"
                if m[k] and m[k] > ts(NOW):
                    m[k] = ""
            if m["status"] in ("Delivered", "Opened", "Clicked", "Replied"):
                m["status"] = ("Replied" if m["replied"] else "Clicked" if m["clicked"] else
                               "Opened" if m["opened"] else "Delivered")
            messages.append(m)
            activities.append({"lead_id": i, "type": ch, "at": m["sent"], "by": m["by"],
                               "text": (m["subject"] or m["preview"]) + f"  [{m['status']}]"})
            lead["last_contact"] = m["sent"]
            t += timedelta(days=random.randint(1, 4), hours=random.randint(0, 5))
            if n == 1 and status in ("Demo Booked", "Won"):
                activities.append({"lead_id": i, "type": "call", "at": ts(t - timedelta(hours=20)), "by": lead["assigned"] or "Victor",
                                   "text": "Called the owner, 6 min. Wants to see the floor plan and kiosk features."})
        if status == "Demo Booked":
            lead["next_step"] = f"Demo {(NOW + timedelta(days=random.randint(1, 6))).strftime('%a %b %d')}, 2:00 PM"
        elif status == "Interested":
            lead["next_step"] = "Call back to book a demo"
        elif status == "Contacted":
            lead["next_step"] = "Follow-up email in 3 days"
        mine = [m for m in messages if m["lead_id"] == i]
        latest = max([lead["last_contact"]] + [m["replied"] for m in mine if m["replied"]]
                     + [a["at"] for a in activities if a["lead_id"] == i])
        status_at = min(ts(datetime.fromisoformat(latest) + timedelta(hours=1)), ts(NOW))
        activities.append({"lead_id": i, "type": "status", "at": status_at, "by": lead["assigned"] or "Victor",
                           "text": f"Status changed to {status}"})
    activities.append({"lead_id": i, "type": "import", "at": "2026-11-14T09:00", "by": "Import",
                       "text": f"Imported from Google Sheet (found on {l.found_on})"})
    out_leads.append(lead)

data = {"generated": ts(NOW), "users": USERS, "statuses": [s for s, _ in STATUSES], "campaigns": CAMPAIGNS,
        "leads": out_leads, "messages": messages, "activities": activities}
(Path(__file__).parent / "assets" / "data.js").write_text(
    "// SAMPLE DATA for the mockup. Restaurants are real; statuses, emails, messages and activity are made up.\n"
    "window.CRM = " + json.dumps(data, ensure_ascii=False, indent=0) + ";\n", encoding="utf-8")
print(len(out_leads), "leads,", len(messages), "messages,", len(activities), "activities")
