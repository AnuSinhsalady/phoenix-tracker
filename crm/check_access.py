"""Checks the CRM's access rules on the live Supabase database, then undoes everything it did.

Run:  .venv\\Scripts\\python.exe crm\\check_access.py
It pretends to be: someone signed out, a stranger with an account, and a team member (Victor),
the same way Supabase's Data API does, and checks what each one can read and change.
"""
import json
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from migrate import connect  # noqa: E402

TEAM_EMAIL = "check-victor@example.invalid"   # given to Victor's row only inside the undone transaction
STRANGER = "stranger@example.invalid"


def be(pg, role, email=None):
    pg.execute("RESET ROLE")
    pg.execute("SELECT set_config('request.jwt.claims', %s, true)",
               (json.dumps({"role": role, "email": email} if email else {"role": role}),))
    pg.execute(f"SET LOCAL ROLE {role}")


def blocked(pg, sql, params=()):
    """True when the database refuses the statement (or it changes no rows)."""
    try:
        with pg.transaction():
            cur = pg.execute(sql, params)
            return cur.rowcount == 0
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.CheckViolation):
        return True


def run_checks(pg) -> list[tuple[bool, str]]:
    results = []
    ok = lambda cond, label: results.append((bool(cond), label))
    rid = pg.execute("SELECT id FROM restaurants WHERE name = 'Luv-It Frozen Custard' LIMIT 1").fetchone()[0]
    victor, anu = (pg.execute("SELECT id FROM users WHERE name = %s", (n,)).fetchone()[0] for n in ("Victor", "Anu"))
    pg.execute("UPDATE users SET email = %s WHERE id = %s", (TEAM_EMAIL, victor))

    be(pg, "anon")
    ok(blocked(pg, "SELECT 1 FROM restaurants LIMIT 1"), "Signed out: can't read restaurants")
    ok(blocked(pg, "UPDATE restaurants SET status = 'Won' WHERE id = %s", (rid,)), "Signed out: can't change a status")

    be(pg, "authenticated", STRANGER)
    ok(pg.execute("SELECT count(*) FROM restaurants").fetchone()[0] == 0, "Stranger with an account: sees 0 restaurants")
    ok(pg.execute("SELECT count(*) FROM users").fetchone()[0] == 0, "Stranger: sees no users")
    ok(blocked(pg, "UPDATE restaurants SET status = 'Won' WHERE id = %s", (rid,)), "Stranger: can't change a status")
    ok(blocked(pg, "INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'note', 'x')", (rid,)), "Stranger: can't add notes")

    be(pg, "authenticated", TEAM_EMAIL)
    n = pg.execute("SELECT count(*) FROM restaurants").fetchone()[0]
    ok(n > 5000, f"Team member: sees all {n} restaurants")
    pg.execute("UPDATE restaurants SET status = 'Interested', assigned_to = %s WHERE id = %s", (anu, rid))
    log = pg.execute("SELECT body, user_id FROM activities WHERE restaurant_id = %s ORDER BY id DESC LIMIT 2", (rid,)).fetchall()
    ok({b for b, _ in log} == {"Status changed from New to Interested", "Assigned to Anu"} and all(u == victor for _, u in log),
       "Changing status and owner writes both into the timeline, signed by Victor")
    pg.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'call', 'Left voicemail')", (rid,))
    who, last = pg.execute("SELECT a.user_id, r.last_contact_at FROM activities a JOIN restaurants r ON r.id = a.restaurant_id "
                           "WHERE a.restaurant_id = %s AND a.type = 'call' ORDER BY a.id DESC LIMIT 1", (rid,)).fetchone()
    ok(who == victor and last is not None, "Logging a call signs it as Victor and updates 'last contacted'")
    rid2 = pg.execute("SELECT id FROM restaurants WHERE status = 'New' AND id <> %s LIMIT 1", (rid,)).fetchone()[0]
    pg.execute("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'call', 'No answer')", (rid2,))
    ok(pg.execute("SELECT status FROM restaurants WHERE id = %s", (rid2,)).fetchone()[0] == "Contacted",
       "A call on a New restaurant moves it to Contacted")
    ok(blocked(pg, "INSERT INTO messages(restaurant_id, channel, to_address, body, status) VALUES (%s, 'email', 'a@b.example', 'x', 'Opened')", (rid,)),
       "Can't fake tracked sends (the messages table is read-only)")
    ok(blocked(pg, "INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'status', 'Status changed to Won')", (rid,)),
       "Can't fake a status-change line in the timeline")
    ok(blocked(pg, "INSERT INTO activities(restaurant_id, user_id, type, body) VALUES (%s, %s, 'note', 'x')", (rid, anu)),
       "Can't write a note in someone else's name")
    ok(blocked(pg, "DELETE FROM activities WHERE restaurant_id = %s", (rid,)), "History can't be erased")
    ok(blocked(pg, "DELETE FROM restaurants WHERE id = %s", (rid,)), "Restaurants can't be deleted")
    ok(blocked(pg, "UPDATE restaurants SET status = 'Maybe' WHERE id = %s", (rid,)), "Statuses must be on the list")
    ok(blocked(pg, "UPDATE users SET name = 'Boss' WHERE id = %s", (victor,)), "Users can't be edited from the app")
    rem = pg.execute("INSERT INTO reminders(restaurant_id, due_at, note) VALUES (%s, now() + interval '1 day', 'Call back') "
                     "RETURNING user_id", (rid,)).fetchone()[0]
    ok(rem == victor, "A new follow-up belongs to whoever created it")
    pg.execute("UPDATE restaurants SET email = 'owner@luvit.example' WHERE id = %s", (rid,))
    ok(pg.execute("SELECT body FROM activities WHERE restaurant_id = %s ORDER BY id DESC LIMIT 1", (rid,)).fetchone()[0] == "Updated email",
       "Editing contact details is noted in the timeline")
    pg.execute("RESET ROLE")
    return results


def main() -> None:
    with connect() as pg:
        try:
            results = run_checks(pg)
        finally:
            pg.rollback()
    for passed, label in results:
        print(("  pass  " if passed else "  FAIL  ") + label)
    print("Everything above was undone." + ("" if all(p for p, _ in results) else "  SOME CHECKS FAILED."))
    sys.exit(0 if all(p for p, _ in results) else 1)


if __name__ == "__main__":
    main()
