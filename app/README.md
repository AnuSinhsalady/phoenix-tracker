# Phoenix POS CRM (the real app)

The working CRM, built from the mockups in `../mockups`. Plain HTML + Bootstrap 6, no build step.
Data lives in Supabase; every page reads and saves there directly.

**Run it on this computer**

```powershell
.venv\Scripts\python.exe -m http.server 8766 --bind 127.0.0.1 --directory app
```

Then open http://localhost:8766 and sign in.

**What works:** sign in / sign out / change password, dashboard, leads list (search, filters, closest first,
bulk assign, CSV download, add lead), restaurant page (status, owner, contact details, calls, notes,
follow-ups, permission to text, do not contact, email/text templates you send from your own mailbox and log).

**How new is a business:** `crm/import_licenses.py` matches restaurants to business licenses
(City of Las Vegas open data + Clark County's monthly new-business lists) and adds newly licensed
restaurants that aren't on the maps yet. City months are estimated from the license number (marked ~).
Re-run it monthly; it keeps the county PDFs in `data/licenses/` because the county deletes old ones.

**Not built yet:** sending email and texts from the CRM (Outreach page), importing new map sweeps (Import page).

**How it's protected:** `assets/config.js` holds the Supabase publishable key, which is public by design.
The database rules in `crm/migrations/` decide access: only people whose login email is in the `users`
table can read or change anything. `crm/check_access.py` tests those rules against the live database.

**Who can sign in:** add the person in Supabase > Authentication > Users (Create new user, auto confirm),
then put the same email in the `users` table.

**Online:** https://phoenix-crm.anusinhsalady.workers.dev (Cloudflare Workers, static files only).
To publish changes, from this folder: `cf deploy .` (needs `cf auth login` once).
`_headers` sets the security headers; `.assetsignore` keeps README and package.json offline.
