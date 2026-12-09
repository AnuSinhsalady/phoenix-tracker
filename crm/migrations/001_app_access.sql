-- 001: let the CRM screens talk to the database directly, for signed-in team members only.
--
-- The screens use Supabase's Data API with the project's publishable key. That key is public by design:
-- what protects the data is the rules below. Someone counts as a team member when their login email is
-- in the users table. Everyone else (signed in or not) reads nothing and changes nothing.

-- New restaurant columns: map position (for "closest first") and when we last reached out.
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS lat double precision;
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS lng double precision;
ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS last_contact_at timestamptz;
CREATE INDEX IF NOT EXISTS reminders_open ON reminders(due_at) WHERE done_at IS NULL;
CREATE INDEX IF NOT EXISTS activities_recent ON activities(created_at DESC);

-- Which users row is signed in (matched by login email); empty for anyone not on the team.
CREATE OR REPLACE FUNCTION public.crm_user_id() RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT id FROM public.users WHERE lower(email) = lower(auth.jwt() ->> 'email')
$$;
CREATE OR REPLACE FUNCTION public.is_crm_user() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT public.crm_user_id() IS NOT NULL
$$;
REVOKE EXECUTE ON FUNCTION public.crm_user_id(), public.is_crm_user() FROM public, anon;
GRANT EXECUTE ON FUNCTION public.crm_user_id(), public.is_crm_user() TO authenticated;

-- Calls, notes and follow-ups are signed by whoever is logged in.
ALTER TABLE activities ALTER COLUMN user_id SET DEFAULT public.crm_user_id();
ALTER TABLE reminders  ALTER COLUMN user_id SET DEFAULT public.crm_user_id();

-- The history writes itself: changing a restaurant's status, owner, contact details or permissions
-- adds a line to its timeline, signed by whoever made the change.
CREATE OR REPLACE FUNCTION public.restaurants_log_changes() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  who bigint := public.crm_user_id();
  changed text[] := '{}';
BEGIN
  NEW.updated_at := now();
  IF NEW.status IS DISTINCT FROM OLD.status THEN
    INSERT INTO activities(restaurant_id, user_id, type, body)
    VALUES (NEW.id, who, 'status', format('Status changed from %s to %s', OLD.status, NEW.status));
  END IF;
  IF NEW.assigned_to IS DISTINCT FROM OLD.assigned_to THEN
    INSERT INTO activities(restaurant_id, user_id, type, body)
    VALUES (NEW.id, who, 'note', 'Assigned to ' || coalesce((SELECT name FROM users WHERE id = NEW.assigned_to), 'nobody'));
  END IF;
  IF NEW.sms_consent_at IS DISTINCT FROM OLD.sms_consent_at THEN
    INSERT INTO activities(restaurant_id, user_id, type, body)
    VALUES (NEW.id, who, 'note', CASE WHEN NEW.sms_consent_at IS NULL THEN 'Permission to text removed' ELSE 'Said yes to texts' END);
  END IF;
  IF NEW.do_not_contact IS DISTINCT FROM OLD.do_not_contact THEN
    INSERT INTO activities(restaurant_id, user_id, type, body)
    VALUES (NEW.id, who, 'note', CASE WHEN NEW.do_not_contact THEN 'Marked do not contact' ELSE 'Do not contact removed' END);
  END IF;
  IF NEW.phone   IS DISTINCT FROM OLD.phone   THEN changed := array_append(changed, 'phone'); END IF;
  IF NEW.email   IS DISTINCT FROM OLD.email   THEN changed := array_append(changed, 'email'); END IF;
  IF NEW.website IS DISTINCT FROM OLD.website THEN changed := array_append(changed, 'website'); END IF;
  IF cardinality(changed) > 0 THEN
    INSERT INTO activities(restaurant_id, user_id, type, body)
    VALUES (NEW.id, who, 'note', 'Updated ' || array_to_string(changed, ', '));
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS restaurants_log_changes ON restaurants;
CREATE TRIGGER restaurants_log_changes BEFORE UPDATE ON restaurants
  FOR EACH ROW EXECUTE FUNCTION public.restaurants_log_changes();

-- Logging a call (or, later, sending an email or text) updates "last contacted",
-- and moves a New restaurant to Contacted.
CREATE OR REPLACE FUNCTION public.activities_touch_restaurant() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  IF NEW.type IN ('call', 'email', 'sms') THEN
    UPDATE restaurants
       SET last_contact_at = NEW.created_at,
           status = CASE WHEN status = 'New' THEN 'Contacted' ELSE status END
     WHERE id = NEW.restaurant_id;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS activities_touch_restaurant ON activities;
CREATE TRIGGER activities_touch_restaurant AFTER INSERT ON activities
  FOR EACH ROW EXECUTE FUNCTION public.activities_touch_restaurant();
REVOKE EXECUTE ON FUNCTION public.restaurants_log_changes(), public.activities_touch_restaurant() FROM public, anon, authenticated;

-- Who may do what through the Data API. Nobody signed out gets anything.
REVOKE ALL ON users, restaurants, activities, messages, reminders FROM anon, authenticated;
GRANT SELECT                         ON users       TO authenticated;
GRANT SELECT, INSERT, UPDATE         ON restaurants TO authenticated;  -- no deleting: use "Not a Fit"
GRANT SELECT, INSERT                 ON activities  TO authenticated;  -- history can't be edited or erased
GRANT SELECT                         ON messages    TO authenticated;  -- only the sending service will write here
GRANT SELECT, INSERT, UPDATE, DELETE ON reminders   TO authenticated;

-- (select ...) makes Postgres check membership once per request instead of once per row.
DROP POLICY IF EXISTS team_read ON users;
CREATE POLICY team_read ON users FOR SELECT TO authenticated USING ((SELECT public.is_crm_user()));

DROP POLICY IF EXISTS team_all ON restaurants;
CREATE POLICY team_all ON restaurants FOR ALL TO authenticated
  USING ((SELECT public.is_crm_user())) WITH CHECK ((SELECT public.is_crm_user()));

DROP POLICY IF EXISTS team_read ON activities;
CREATE POLICY team_read ON activities FOR SELECT TO authenticated USING ((SELECT public.is_crm_user()));
-- People add calls and notes in their own name. Status lines, imports and sent messages are written
-- by the database itself, so nobody can fake a "sent" email or sign as someone else.
DROP POLICY IF EXISTS team_add ON activities;
CREATE POLICY team_add ON activities FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_crm_user()) AND user_id = (SELECT public.crm_user_id()) AND type IN ('call', 'note'));

DROP POLICY IF EXISTS team_read ON messages;
CREATE POLICY team_read ON messages FOR SELECT TO authenticated USING ((SELECT public.is_crm_user()));

DROP POLICY IF EXISTS team_all ON reminders;
CREATE POLICY team_all ON reminders FOR ALL TO authenticated
  USING ((SELECT public.is_crm_user())) WITH CHECK ((SELECT public.is_crm_user()));
