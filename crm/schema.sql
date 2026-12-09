-- Phoenix POS CRM database (SQLite). Five tables, linked by ID numbers.
-- The same SQL runs on Cloudflare D1 (SQLite) if the CRM moves online.

PRAGMA foreign_keys = ON;

-- One row per person who uses the CRM.
CREATE TABLE IF NOT EXISTS users (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  email       TEXT UNIQUE,                       -- filled in when logins are set up
  created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per restaurant (a lead).
CREATE TABLE IF NOT EXISTS restaurants (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL,
  phone           TEXT,
  email           TEXT,
  cuisine         TEXT,
  address         TEXT,
  city            TEXT,
  zip             TEXT,
  website         TEXT,
  hours           TEXT,
  status          TEXT NOT NULL DEFAULT 'New'
                  CHECK (status IN ('New', 'Contacted', 'Interested', 'Demo Booked', 'Won', 'Lost', 'Not a Fit')),
  assigned_to     INTEGER REFERENCES users(id),  -- who owns this lead (empty = nobody yet)
  sms_consent_at  TEXT,                          -- when they said yes to texts; empty = no texting
  do_not_contact  INTEGER NOT NULL DEFAULT 0 CHECK (do_not_contact IN (0, 1)),
  found_on        TEXT,                          -- which map sources found it
  tomtom_id       TEXT UNIQUE,                   -- source IDs: how a re-import finds the same restaurant
  geoapify_id     TEXT UNIQUE,
  created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS restaurants_status ON restaurants(status);
CREATE INDEX IF NOT EXISTS restaurants_zip ON restaurants(zip);
CREATE INDEX IF NOT EXISTS restaurants_assigned ON restaurants(assigned_to);

-- One row per thing that happened: a call, a note, a status change, an import.
CREATE TABLE IF NOT EXISTS activities (
  id             INTEGER PRIMARY KEY,
  restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
  user_id        INTEGER REFERENCES users(id),
  type           TEXT NOT NULL CHECK (type IN ('call', 'note', 'status', 'email', 'sms', 'import')),
  body           TEXT NOT NULL,
  created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS activities_restaurant ON activities(restaurant_id, created_at);

-- One row per email or text sent, with what happened to it (the tracking).
CREATE TABLE IF NOT EXISTS messages (
  id             INTEGER PRIMARY KEY,
  restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
  user_id        INTEGER REFERENCES users(id),
  channel        TEXT NOT NULL CHECK (channel IN ('email', 'sms')),
  to_address     TEXT NOT NULL,
  subject        TEXT,
  body           TEXT NOT NULL,
  status         TEXT NOT NULL DEFAULT 'Queued'
                 CHECK (status IN ('Queued', 'Sent', 'Delivered', 'Opened', 'Clicked', 'Replied', 'Bounced', 'Unsubscribed')),
  sent_at        TEXT,
  delivered_at   TEXT,
  opened_at      TEXT,
  clicked_at     TEXT,
  replied_at     TEXT,
  provider_id    TEXT                            -- the email/text service's ID, to match tracking updates
);
CREATE INDEX IF NOT EXISTS messages_restaurant ON messages(restaurant_id);

-- One row per follow-up someone needs to do.
CREATE TABLE IF NOT EXISTS reminders (
  id             INTEGER PRIMARY KEY,
  restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
  user_id        INTEGER NOT NULL REFERENCES users(id),
  due_at         TEXT NOT NULL,
  note           TEXT NOT NULL,
  done_at        TEXT                            -- empty = still to do
);
CREATE INDEX IF NOT EXISTS reminders_due ON reminders(user_id, done_at, due_at);
