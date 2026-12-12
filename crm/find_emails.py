"""Finds a contact email for restaurants that have a website but no email yet, by
reading each restaurant's own homepage (and its Contact page if the homepage has
no email). Public pages only: no sign-in, no forms submitted, nothing written to
any site. Only ever fills in an empty email; never overwrites one already saved.

Run:
    .venv\\Scripts\\python.exe crm\\find_emails.py                 # all candidates
    .venv\\Scripts\\python.exe crm\\find_emails.py --limit 200     # a smaller batch
    .venv\\Scripts\\python.exe crm\\find_emails.py --workers 16    # more parallel requests

Safe to stop (Ctrl+C) and run again later: what was found so far is saved, and restaurants that already
got an email, or that this run already tried and found none for, are skipped next time unless
--retry-failed is passed.
"""
import argparse
import re
import sys
import threading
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
TIMEOUT = (5, 8)            # seconds to connect, seconds to wait for each chunk of the page
PAGE_DEADLINE_S = 20        # a site that drips its page out slowly is given up on after this long
MAX_PAGE_BYTES = 1_500_000  # never read more than this of one page
CONTACT_PATHS = ["/contact", "/contact-us", "/contact.html", "/about", "/about-us"]

# "Websites" that are really a social profile or a delivery/ordering platform, not the
# restaurant's own site. Scraping these for an email would find the platform's, not theirs.
# A site counts as one of these when its host IS the name or ends with '.' + the name (m.facebook.com).
NOT_THE_RESTAURANTS_SITE = {
    "facebook.com", "instagram.com", "yelp.com", "grubhub.com", "doordash.com", "ubereats.com",
    "toasttab.com", "google.com", "foursquare.com", "tripadvisor.com", "opentable.com", "x.com",
    "twitter.com", "linktr.ee", "linktree.com", "menupix.com", "allmenus.com", "chownow.com",
    "tiktok.com", "youtube.com", "linkedin.com", "mapquest.com", "bing.com", "seamless.com", "slicelife.com",
    "postmates.com", "caviar.com", "restaurantji.com", "zomato.com", "resy.com", "exploretock.com", "tock.com",
    "apple.com", "maps.apple.com", "waze.com", "pinterest.com", "eventbrite.com",
}
# Email domains that belong to the website builder, tracker or ordering platform, not the restaurant.
# Matched the same way: the domain itself or any subdomain (o123.ingest.sentry.io).
JUNK_DOMAINS = {
    "wixpress.com", "sentry.io", "sentry-next.wixpress.com", "example.com", "domain.com",
    "yourdomain.com", "yourwebsite.com", "mysite.com", "sitename.com", "test.com", "godaddy.com", "secureserver.net",
    "squarespace.com", "schema.org", "w3.org", "cloudflare.com", "wordpress.com", "wordpress.org", "weebly.com",
    "wix.com", "wixsite.com", "shopify.com", "mailchimp.com", "hubspot.com", "constantcontact.com", "sendgrid.net",
    "toasttab.com", "doordash.com", "grubhub.com", "ubereats.com", "yelp.com", "facebook.com", "google.com",
    "gstatic.com", "googleapis.com", "gravatar.com", "github.com", "jquery.com", "fontawesome.com", "apple.com",
    "microsoft.com", "paypal.com", "stripe.com", "getbento.com", "bentobox.com", "popmenu.com", "chownow.com",
    "opentable.com", "resy.com", "tock.com",
}
# Free personal mailboxes. A small restaurant's owner often really does use one, so such an address
# beats an unrelated business domain (a web designer's), but not an address on the restaurant's own domain.
PERSONAL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com", "live.com", "msn.com",
    "me.com", "comcast.net", "cox.net", "att.net", "sbcglobal.net", "protonmail.com", "proton.me", "ymail.com",
}
# Addresses nobody reads.
JUNK_LOCAL = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster|bounce[sd]?)$", re.I)
# Generic 'info' inboxes (info@, info.lasvegas@, information@...). The sales team found these are never answered,
# so they are not worth collecting; a page's other address (owner@, hello@, a gmail) is used instead, or none.
INFO_LOCAL = re.compile(r"^info", re.I)
# Matches things like 'logo@2x.png' (an image name) and 'app@2.css': the 'TLD' is really a file extension.
FILE_EXT = re.compile(r"\.(png|jpe?g|gif|svg|webp|bmp|ico|avif|tiff?|css|js|mjs|woff2?|ttf|eot|otf|pdf|mp[34]|webm|"
                      r"map|json|xml|php|aspx?|html?)$", re.I)
# Percent signs are allowed here on purpose: '%20info@x.com' is caught, decoded and cleaned in _clean().
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9\-]+(?:\.[a-zA-Z0-9\-]+)*\.[a-zA-Z]{2,}")
STRICT_EMAIL_RE = re.compile(r"[a-zA-Z0-9._+\-]+@[a-zA-Z0-9\-]+(?:\.[a-zA-Z0-9\-]+)*\.[a-zA-Z]{2,}")
# 'info [at] foo [dot] com' and 'info(at)foo.com'
OBFUSCATED_AT = re.compile(r"\s*[\[(]\s*at\s*[\])]\s*", re.I)
OBFUSCATED_DOT = re.compile(r"\s*[\[(]\s*dot\s*[\])]\s*", re.I)

NO_EMAIL_NOTE = "Checked the restaurant's website: no email address found."
UNREACHABLE_NOTE = "Checked the restaurant's website: could not reach it."


def normalize_url(website: str) -> str:
    """'hellotokyolasvegas.com' -> 'http://hellotokyolasvegas.com' (a bare domain has no host to urlsplit)."""
    website = (website or "").strip()
    if website and "://" not in website and not website.lower().startswith(("mailto:", "tel:")):
        website = "http://" + website.lstrip("/")
    return website


def host_of(website: str) -> str:
    """Lower-case host without 'www.', port or sign-in part."""
    try:
        host = urlsplit(normalize_url(website)).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _is_or_under(host: str, names: set[str]) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def real_site(website: str) -> bool:
    host = host_of(website)
    return bool(host) and "." in host and not _is_or_under(host, NOT_THE_RESTAURANTS_SITE) and ".poi.place" not in host


def _is_own_domain(domain: str, own: set[str]) -> bool:
    """Same site, or one is a subdomain of the other (info@foo.com on order.foo.com)."""
    return any(domain == o or domain.endswith("." + o) or o.endswith("." + domain) for o in own if o)


def decode_cfemail(hex_text: str) -> str:
    """Cloudflare hides addresses as '<a data-cfemail="hex">[email protected]</a>': first byte is the XOR key."""
    try:
        data = bytes.fromhex(hex_text.strip())
        return "".join(chr(b ^ data[0]) for b in data[1:])
    except ValueError:
        return ""


def _clean(raw: str) -> str | None:
    """One well-formed, lower-case address from a scraped string, or None."""
    if "%" in raw:
        raw = unquote(raw)
    raw = re.sub(r"^u00[0-9a-f]{2}", "", raw, flags=re.I)        # '>info@x.com' left over from page scripts
    m = STRICT_EMAIL_RE.search(raw)
    if not m:
        return None
    return m.group(0).strip(".,;:<>()[]{}\"'-_").lower()


def _candidates(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href[:7].lower() == "mailto:":
            # several recipients ('a@x.com,b@x.com') and '?subject=' parts are possible: take every address in it
            out += EMAIL_RE.findall(unquote(href[7:].split("?")[0]))
        elif "email-protection#" in href:
            out.append(decode_cfemail(href.split("#", 1)[1]))
    for tag in soup.find_all(attrs={"data-cfemail": True}):
        out.append(decode_cfemail(tag["data-cfemail"]))
    text = OBFUSCATED_DOT.sub(".", OBFUSCATED_AT.sub("@", soup.get_text(" ")))
    out += EMAIL_RE.findall(text)
    return out


def extract_email(html: str, page_domain: "str | set[str]") -> str | None:
    """Best contact address on a page: the site's own domain first, then a personal mailbox (gmail...), then others.
    Image names, platform and tracker addresses, no-reply addresses and placeholders are never returned."""
    own = {page_domain} if isinstance(page_domain, str) else set(page_domain)
    seen, ranked = set(), []
    for raw in _candidates(html):
        addr = _clean(raw)
        if not addr or addr in seen:
            continue
        seen.add(addr)
        local, domain = addr.rsplit("@", 1)
        if (FILE_EXT.search(addr) or _is_or_under(domain, JUNK_DOMAINS) or JUNK_LOCAL.match(local) or INFO_LOCAL.match(local)
                or len(local) > 64 or re.fullmatch(r"[0-9a-f]{16,}", local)):   # long hex = a tracker's id
            continue
        rank = 0 if _is_own_domain(domain, own) else 1 if domain in PERSONAL_DOMAINS else 2
        ranked.append((rank, addr))
    ranked.sort(key=lambda t: t[0])       # stable: the page's own order breaks ties (mailto links come first)
    return ranked[0][1] if ranked else None


# One Session per thread: a requests.Session is not guaranteed safe to share between threads.
_local = threading.local()


def thread_session() -> requests.Session:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session


def _get(session, url: str):
    """(response, text) for a page, or (None, '') on a network error. Reads at most MAX_PAGE_BYTES, gives up on a
    page that takes longer than PAGE_DEADLINE_S, and skips anything that is not text (PDFs, images, downloads)."""
    try:
        r = session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True, stream=True)
    except (requests.RequestException, ValueError):
        return None, ""
    try:
        kind = (r.headers.get("Content-Type") or "").lower()
        if kind and "html" not in kind and "text" not in kind and "xml" not in kind:
            return r, ""
        chunks, size, t0 = [], 0, time.time()
        for chunk in r.iter_content(16384):
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_PAGE_BYTES or time.time() - t0 > PAGE_DEADLINE_S:
                break
        return r, b"".join(chunks).decode(r.encoding or "utf-8", "replace")
    except (requests.RequestException, ValueError, LookupError):
        return None, ""
    finally:
        r.close()


def _get_with_retry(session, url: str, tries: int = 2):
    """A busy site, a timeout or a dropped connection gets one more chance; 'not found' and the like do not."""
    for attempt in range(tries):
        r, text = _get(session, url)
        if r is not None and r.status_code < 500 and r.status_code != 429:
            return r, text
        if attempt < tries - 1:
            time.sleep(1.5)
    return r, text


def find_email(session, website: str) -> tuple[str | None, bool]:
    """(email or None, reached) for one restaurant. `reached` is False when the site could not be loaded at all
    (down, timed out, server error), so the caller does not record that as 'checked: no email'."""
    website = normalize_url(website)
    own = {host_of(website)}
    r, text = _get_with_retry(session, website)
    if r is None and website.lower().startswith("http://"):
        r, text = _get_with_retry(session, "https://" + website[7:], tries=1)   # some sites only answer on https
    if r is None or r.status_code >= 500 or r.status_code == 429:
        return None, False
    own.add(host_of(r.url))
    email = extract_email(text, own) if r.ok else None
    if email:
        return email, True
    base = f"{urlsplit(r.url).scheme}://{urlsplit(r.url).netloc}"
    for path in CONTACT_PATHS:
        cr, ctext = _get(session, urljoin(base, path))
        if cr is not None and cr.ok:
            email = extract_email(ctext, own)
            if email:
                return email, True
    return None, True


def save_results(found: dict[int, str], none_found: list[int], unreachable: list[int]) -> None:
    """Writes one batch of results. Emails only fill empty fields."""
    if not (found or none_found or unreachable):
        return
    with connect() as pg:
        with pg.cursor() as cur:
            cur.execute("ALTER TABLE restaurants DISABLE TRIGGER restaurants_log_changes")  # bulk enrichment, not a team action
            cur.executemany(
                "UPDATE restaurants SET email = %s WHERE id = %s AND (email IS NULL OR email = '')",
                [(email, rid) for rid, email in found.items()])
            cur.executemany("INSERT INTO activities(restaurant_id, type, body) VALUES (%s, 'import', %s)",
                            [(rid, NO_EMAIL_NOTE) for rid in none_found] +
                            [(rid, UNREACHABLE_NOTE) for rid in unreachable])
            cur.execute("ALTER TABLE restaurants ENABLE TRIGGER restaurants_log_changes")
        pg.commit()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="Stop after trying this many restaurants")
    ap.add_argument("--workers", type=int, default=10, help="Parallel requests (default 10)")
    ap.add_argument("--retry-failed", action="store_true",
                     help="Try again restaurants an earlier run found no email for, or could not reach")
    args = ap.parse_args()

    with connect() as pg:
        where = "website <> '' AND (email IS NULL OR email = '') AND COALESCE(website_status, '') NOT LIKE 'dead%'"   # dead = domain gone
        if not args.retry_failed:
            # NOT EXISTS, not NOT IN: one NULL restaurant_id would make NOT IN skip every restaurant
            where += (" AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.restaurant_id = restaurants.id "
                      "AND a.type = 'import' AND a.body IN (%s, %s))")
        params = () if args.retry_failed else (NO_EMAIL_NOTE, UNREACHABLE_NOTE)
        rows = pg.execute(f"SELECT id, name, website FROM restaurants WHERE {where} ORDER BY id", params).fetchall()
    rows = [(rid, name, w) for rid, name, w in rows if real_site(w)]
    if args.limit:
        rows = rows[:args.limit]
    print(f"Checking {len(rows)} restaurant website(s) for a contact email ({args.workers} at a time)...")
    if not rows:
        return

    found: dict[int, str] = {}
    none_found: list[int] = []
    unreachable: list[int] = []
    saved = [0, 0, 0]
    done = 0
    t0 = time.time()

    def flush() -> None:
        nonlocal found, none_found, unreachable
        save_results(found, none_found, unreachable)
        saved[0] += len(found)
        saved[1] += len(none_found)
        saved[2] += len(unreachable)
        found, none_found, unreachable = {}, [], []

    pool = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futures = {pool.submit(lambda w: find_email(thread_session(), w), w): rid for rid, _name, w in rows}
        for fut in as_completed(futures):
            rid = futures[fut]
            done += 1
            try:
                email, reached = fut.result()
            except Exception:
                email, reached = None, False
            if email:
                found[rid] = email
            elif reached:
                none_found.append(rid)
            else:
                unreachable.append(rid)
            if done % 200 == 0 or done == len(rows):
                mins = (time.time() - t0) / 60
                print(f"  {done}/{len(rows)} checked, {saved[0] + len(found)} emails found ({mins:.1f} min)")
                flush()   # keep what was found even if the run is stopped or the connection drops later
    except KeyboardInterrupt:
        print("Stopped: saving what was found so far...")
        pool.shutdown(wait=False, cancel_futures=True)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        flush()
    print(f"Saved {saved[0]} email(s). {saved[1]} site(s) had none we could find; {saved[2]} could not be reached.")


if __name__ == "__main__":
    main()
