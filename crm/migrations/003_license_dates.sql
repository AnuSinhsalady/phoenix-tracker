-- 003: when each restaurant got its business license, so the CRM can filter for new businesses
-- (and new owners: a change of ownership needs a new license too). Filled in by crm/import_licenses.py.
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS license_no text;              -- e.g. G74-04151, or "Clark County 2026-10 #11"
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS license_source text;          -- 'City of Las Vegas' or 'Clark County'
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS license_status text;          -- the licensing office's status: Active, Pending, ...
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS licensed_on date;             -- first day of the month licensed
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS licensed_on_estimated boolean NOT NULL DEFAULT false;  -- true = worked out from the license number
CREATE INDEX IF NOT EXISTS restaurants_licensed_on ON restaurants(licensed_on);
