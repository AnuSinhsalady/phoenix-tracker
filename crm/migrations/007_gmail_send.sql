-- 007: send email from the CRM through the user's own Gmail (the 'gmail' Edge Function).
-- Each CRM user can connect one Gmail account. The Google refresh token is stored encrypted (AES-GCM, key derived from
-- the function's GOOGLE_CLIENT_SECRET), and these tables have Row Level Security with NO policies and no grants:
-- the website can't read them at all; only the Edge Function (service role) can.
CREATE TABLE IF NOT EXISTS gmail_accounts (
  user_id        bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  gmail_address  text NOT NULL,
  refresh_token  text NOT NULL,              -- encrypted: base64(iv || ciphertext)
  connected_at   timestamptz NOT NULL DEFAULT now()
);
-- One-time 'state' values for the Google sign-in round trip (stops a forged callback); expire after 15 minutes.
CREATE TABLE IF NOT EXISTS gmail_oauth_states (
  state       text PRIMARY KEY,
  user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  return_to   text NOT NULL DEFAULT 'outreach',
  created_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE gmail_accounts     ENABLE ROW LEVEL SECURITY;
ALTER TABLE gmail_oauth_states ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON gmail_accounts, gmail_oauth_states FROM anon, authenticated;
