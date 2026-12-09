# Phoenix POS CRM: clickable mockups

Bootstrap 6 (6.0.0-alpha.2, a pre-release) screens to agree on how the CRM should work before building it.
Restaurants are real (from the map sweep); statuses, emails, messages and activity are **sample data**.
Nothing is sent and nothing is saved: refresh a page and it resets.

**Open:** double-click `index.html` (needs internet for Bootstrap from the CDN). Dark mode by default, like the app; the moon button switches to light.

| Screen | File | What to check |
|---|---|---|
| Dashboard | `index.html` | Pipeline counts, outreach results, next steps, recent activity |
| Leads | `leads.html` | Search and filters, bulk assign, add a lead by hand |
| Restaurant | `lead.html?id=1` | Contact info, permission to text, log a call, send email or text, full timeline with message tracking |
| Outreach | `outreach.html` | Every message sent and its result, per-campaign numbers |
| Import | `import.html` | Excel/CSV or Google Sheet import: match columns, new vs. update vs. duplicate |

**Look:** styled after the Phoenix POS iPad app (floor plan demo): navy surfaces, Phoenix orange,
a centered segmented switch (All Leads / My Leads), and a floating bottom tab bar. It is still plain Bootstrap 6:
`assets/phoenix.css` only swaps Bootstrap's color tokens (sampled from the app) and adds the top bar and tab bar.

**Rules built into the screens**
- Texts only go to restaurants that said yes to texts (recorded with a date); the Text tab is blocked otherwise.
- Every text ends with "Reply STOP to opt out"; every email gets an unsubscribe link and mailing address.
- Unsubscribed restaurants are marked Do not contact, and email and text are blocked for them.
- Importing again updates restaurant details but never overwrites status, owner or notes.

**Regenerate the sample data:** `.venv\Scripts\python.exe mockups\make_sample_data.py`
