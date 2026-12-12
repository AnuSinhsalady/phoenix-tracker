-- 006: which emails are worth sending to, and which websites no longer exist.
-- email_quality comes from the 2026-12-11 audit of every stored email (DNS checks plus a read of each restaurant's own site):
--   A = a named person, or a Gmail-style address with the business's name        (send)
--   B = a role address on the restaurant's own domain (hello@, contact@, events@) or other personal mail (send)
--   C = reservations@ / groupdining@ style addresses, usually the host stand        (second wave)
--   D = the address's domain doesn't match the website; look at it before sending
--   skip = info@, support@, hotel and casino desks, junk, placeholders; call these restaurants instead
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS email_quality text;
-- website_status: 'dead: domain no longer exists' means the web address doesn't resolve, so crawlers stop retrying it.
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS website_status text;
