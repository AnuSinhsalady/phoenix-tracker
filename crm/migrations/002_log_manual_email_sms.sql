-- 002: until the CRM sends emails and texts itself, people email and text from their own mailbox and phone
-- and log it on the restaurant's page. Those log lines count as contact (they update "last contacted").
-- The tracked record of sends (the messages table) stays read-only from the app.
DROP POLICY IF EXISTS team_add ON activities;
CREATE POLICY team_add ON activities FOR INSERT TO authenticated
  WITH CHECK ((SELECT public.is_crm_user()) AND user_id = (SELECT public.crm_user_id()) AND type IN ('call', 'note', 'email', 'sms'));
