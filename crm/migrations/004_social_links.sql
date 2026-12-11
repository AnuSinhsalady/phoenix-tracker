-- 004: each restaurant's Instagram and Facebook page, so the team can see (and reach) them in the CRM.
-- Filled in by crm/find_socials.py from links on the restaurant's own website, or typed in by hand.
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS instagram_url text;          -- e.g. https://www.instagram.com/sagejuicecolv/
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS facebook_url text;           -- e.g. https://www.facebook.com/sagejuicecolv
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS social_source text;          -- where they came from: 'website', 'link-in-bio', 'website-field' or 'manual'
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS socials_checked_at timestamptz;  -- when find_socials.py last read the website (so re-runs skip it)
