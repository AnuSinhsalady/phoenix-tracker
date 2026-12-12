-- 005: who owns each restaurant, so emails can open with "Hi Maria," and dead leads can be spotted.
-- Filled in by crm/import_owners.py from the City of Las Vegas business-license open data (public records), or typed in by hand.
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owner_names text;              -- e.g. "Maria Lopez (Owner), Jose Lopez (Member)"
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owner_first text;              -- first name for a greeting; NULL when we can't be sure of the word order
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owner_entity text;             -- the company on the license, e.g. "Lopez Foods LLC"
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owner_source text;             -- 'City of Las Vegas license G74-06056' or 'manual'
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owner_license_status text;     -- the city's status for that license: Active, Pending, Closed, Denied, ...
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS owners_checked_at timestamptz; -- when import_owners.py last matched it
