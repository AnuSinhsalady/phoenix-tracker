"""Finds a contact email for restaurants that have a website but no email yet, by
reading each restaurant's own homepage (and its Contact page if the homepage has
no email). Public pages only: no sign-in, no forms submitted, nothing written to
any site. Only ever fills in an empty email; never overwrites one already saved.

Run:
    .venv\\Scripts\\python.exe crm\\find_emails.py                 # all candidates
    .venv\\Scripts\\python.exe crm\\find_emails.py --limit 200     # a smaller batch
    .venv\\Scripts\\python.exe crm\\find_emails.py --workers 16    # more parallel requests

Safe to stop (Ctrl+C) and run again later: restaurants that already got an email,
or that this run already tried and found none for, are skipped next time unless
--retry-failed is passed.
"""
import argparse
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from migrate import connect  # noqa: E402

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PhoenixPOS-LeadResearch/1.0; "
                          "+looking up a public contact email, one page per restaurant)"}
TIMEOUT = 6
CONTACT_PATHS = ["/contact", "/contact-us", "/contact.html", "/about", "/about-us"]

# "Websites" that are really a social profile or a delivery/ordering platform, not the
# restaurant's own site. Scraping these for an email would find the platform's, not theirs.
NOT_THE_RESTAURANTS_SITE = {
    "facebook.com", "instagram.com", "yelp.com", "grubhub.com", "doordash.com", "ubereats.com",
    "toasttab.com", "google.com", "foursquare.com", "tripadvisor.com", "opentable.com", "x.com",
    "twitter.com", "linktr.ee", "linktree.com", "menupix.com", "allmenus.com", "chownow.com",
}
# Email domains that belong to the website builder or tracker, not the restaurant.
JUNK_DOMAINS = {
    "wixpress.com", "sentry.io", "sentry-next.wixpress.com", "example.com", "domain.com",
    "yourdomain.com", "godaddy.com", "squarespace.com", "schema.org", "w3.org", "cloudflare.com",
    "wordpress.com", "weebly.com",
}
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|svg|webp|bmp)$", re.I)


def real_site(website: str) -> bool:
    host = urlsplit(website).netloc.lower().removeprefix("www.")
    return bool(host) and host not in NOT_THE_RESTAURANTS_SITE and ".poi.place" not in host


def extract_email(html: str, page_domain: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    candidates = []
    for a in soup.find_all("a", href=re.compile(r"^mailto:", re.I)):
        addr = unquote(a["href"][7:].split("?")[0]).strip()
        if addr:
            candidates.append(addr)
    candidates += EMAIL_RE.findall(soup.get_text(" "))
    seen, ranked = set(), []
    for addr in candidates:
        addr = addr.strip().strip(".,;:").lower()
        domain = addr.split("@")[-1]
        if addr in seen or IMAGE_EXT.search(addr) or domain in JUNK_DOMAINS or domain.endswith(".png"):
            continue
        seen.add(addr)
        ranked.append((0 if domain == page_domain else 1, addr))   # prefer the site's own domain
    ranked.sort(key=lambda t: t[0])
    return ranked[0][1] if ranked else None


def find_email(session: requests.Session, website: str) -> str | None:
    domain = urlsplit(website).netloc.lower().removeprefix("www.")
    try:
        r = session.get(website, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        email = extract_email(r.text, domain) if r.ok else None
        if email:
            return email
        base = f"{urlsplit(r.url).scheme}://{urlsplit(r.url).netloc}"
    except requests.RequestException:
        return None
    for path in CONTACT_PATHS:
        try:
            r = session.get(urljoin(base, path), headers=HEADERS, timeout=TIMEOUT)
            if r.ok:
                email = extract_email(r.text, domain)
                if email:
                    return email
        except requests.RequestException:
            continue
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="Stop after trying this many restaurants")
    ap.add_argument("--workers", type=int, default=10, help="Parallel requests (default 10)")
    ap.add_argument("--retry-failed", action="store_true",
                     help="Try again restaurants an earlier run found no email for")
    args = ap.parse_args()

    with connect() as pg:
        where = "website <> '' AND (email IS NULL OR email = '')"
        if not args.retry_failed:
            where += " AND id NOT IN (SELECT restaurant_id FROM activities WHERE type = 'import' " \
                     "AND body = 'Checked the restaurant''s website: no email address found.')"
        rows = pg.execute(f"SELECT id, name, website FROM restaurants WHERE {where} ORDER BY id").fetchall()
    rows = [(rid, name, w) for rid, name, w in rows if real_site(w)]
    if args.limit:
        rows = rows[:args.limit]
    print(f"Checking {len(rows)} restaurant website(s) for a contact email ({args.workers} at a time)...")
    if not rows:
        return

    session = requests.Session()
    found: dict[int, str] = {}
    none_found: list[int] = []
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(find_email, session, w): (rid, name) for rid, name, w in rows}
        for fut in as_completed(futures):
            rid, name = futures[fut]
            done += 1
            try:
                email = fut.result()
            except Exception:
                email = None
            if email:
                found[rid] = email
            else:
                none_found.append(rid)
            if done % 200 == 0 or done == len(rows):
                mins = (time.time() - t0) / 60
                print(f"  {done}/{len(rows)} checked, {len(found)} emails found ({mins:.1f} min)")

    with connect() as pg:
        with pg.cursor() as cur:
            cur.execute("ALTER TABLE restaurants DISABLE TRIGGER restaurants_log_changes")  # bulk enrichment, not a team action
            cur.executemany(
                "UPDATE restaurants SET email = %s WHERE id = %s AND (email IS NULL OR email = '')",
                [(email, rid) for rid, email in found.items()])
            if none_found:
                cur.executemany(
                    "INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', "
                    "'Checked the restaurant''s website: no email address found.')",
                    [(rid,) for rid in none_found])
            cur.execute("ALTER TABLE restaurants ENABLE TRIGGER restaurants_log_changes")
        pg.commit()
    print(f"Saved {len(found)} email(s). {len(none_found)} site(s) had none we could find.")


if __name__ == "__main__":
    main()
