"""Finds each restaurant's Instagram and Facebook page from links on its OWN website.

It reads the restaurant's homepage (links in the header/footer, plus the schema.org "sameAs" data),
and follows at most two "link in bio" pages (Linktree, Beacons...) if the site links to one.
It never visits Instagram or Facebook, never logs in anywhere, and only fills empty fields.

Run:  .venv\\Scripts\\python.exe crm\\find_socials.py --dry-run --limit 150    (try a sample, writes nothing)
      .venv\\Scripts\\python.exe crm\\find_socials.py                          (all restaurants not checked yet)
      add --retry to look again at restaurants that were already checked
"""
import argparse
import difflib
import json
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
                          "+looking up a restaurant's public social links, one page per restaurant)"}
TIMEOUT = 8
MAX_BYTES = 2_000_000   # a homepage bigger than this is not read past this point
BIO_HOSTS = {"linktr.ee", "linktree.com", "beacons.ai", "bio.link", "lnk.bio", "campsite.bio", "tap.bio",
             "linkin.bio", "allmylinks.com", "carrd.co", "msha.ke", "solo.to", "taplink.cc"}
# "Websites" that are really a social profile or a delivery/ordering platform, not the restaurant's own site.
NOT_THE_RESTAURANTS_SITE = {
    "yelp.com", "grubhub.com", "doordash.com", "ubereats.com", "toasttab.com", "google.com", "foursquare.com",
    "tripadvisor.com", "opentable.com", "x.com", "twitter.com", "menupix.com", "allmenus.com", "chownow.com",
}
# Page paths that are not a profile: posts, share buttons, login walls, site sections.
IG_RESERVED = {"p", "reel", "reels", "explore", "accounts", "stories", "tv", "direct", "about", "legal", "developer",
               "share", "web", "challenge", "tags", "locations", "oauth", "embed", "privacy", "terms", "directory",
               "download", "api", "static", "ar", "docs", "press", "help", "business", "create", "nametag"}
FB_RESERVED = {"sharer", "sharer.php", "share", "share.php", "dialog", "plugins", "tr", "login", "login.php", "help",
               "policies", "privacy", "terms", "about", "events", "groups", "watch", "marketplace", "gaming", "public",
               "ads", "business", "permalink.php", "photo", "photo.php", "story.php", "hashtag", "reel", "reels",
               "video", "videos", "l.php", "home.php", "recover", "r.php", "pages", "people", "profile.php", "media",
               "stories", "search", "notes", "places", "friends", "fbml", "badges", "tr.php", "flx", "ajax"}
# Website builders and platforms link to their OWN accounts in footers: those are not the restaurant.
PLATFORM_HANDLES = {"wix", "wixcom", "squarespace", "godaddy", "wordpress", "weebly", "shopify", "toasttab", "toast",
                    "doordash", "grubhub", "ubereats", "opentable", "yelp", "chownow", "clover", "square", "tripadvisor",
                    "google", "mailchimp", "constantcontact", "bentobox", "facebook", "instagram", "meta", "tiktok",
                    "youtube", "twitter", "spotify", "snapchat", "pinterest", "linkedin", "whatsapp", "gloriafood",
                    "sevenrooms", "resy", "popmenu", "owner", "menufy", "slice", "ezcater", "postmates", "seamless",
                    "cloudflare", "elfsight", "sociablekit", "juicer", "behold"}
IG_HANDLE = re.compile(r"^[A-Za-z0-9._]{2,30}$")
FB_HOSTS = ("facebook.com", "fb.com", "fb.me")
URL_IN_TEXT = re.compile(r"https?://(?:www\.|m\.)?(?:instagram|facebook)\.com/[^\s\"'<>\\)]+", re.I)


def own_site(website: str) -> bool:
    host = urlsplit(website).netloc.lower().removeprefix("www.")
    return bool(host) and host not in NOT_THE_RESTAURANTS_SITE and ".poi.place" not in host


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.").removeprefix("m.")


def clean_instagram(url: str) -> str | None:
    parts = urlsplit(unquote(url.strip()))
    if host_of(url) != "instagram.com":
        return None
    segs = [s for s in parts.path.split("/") if s]
    if not segs or segs[0].lower() in IG_RESERVED:
        return None
    handle = segs[0].lstrip("@")
    if not IG_HANDLE.match(handle) or handle.lower() in PLATFORM_HANDLES or handle.endswith("."):
        return None
    return f"https://www.instagram.com/{handle.lower()}/"


def clean_facebook(url: str) -> str | None:
    parts = urlsplit(unquote(url.strip()))
    host = host_of(url)
    if host == "l.facebook.com" or not any(host == h or host.endswith("." + h) for h in FB_HOSTS):
        return None
    segs = [s for s in parts.path.split("/") if s]
    if not segs:
        return None
    first = segs[0].lower()
    if first == "profile.php":
        m = re.search(r"(?:^|&)id=(\d{5,})", parts.query)
        return f"https://www.facebook.com/profile.php?id={m.group(1)}" if m else None
    if first == "p" and len(segs) >= 2:                       # /p/Restaurant-Name-100012345678/
        return f"https://www.facebook.com/p/{segs[1]}/"
    if first in ("pages", "people") and len(segs) >= 3:       # /pages/Name/123456789
        return f"https://www.facebook.com/{first}/{segs[1]}/{segs[2]}"
    if first in FB_RESERVED or first in PLATFORM_HANDLES:
        return None
    if not re.match(r"^[A-Za-z0-9.\-]{3,80}$", segs[0]) or (segs[0].isdigit() and len(segs[0]) < 8):
        return None                                           # e.g. /2008 is not a page; real numeric page ids are long
    return f"https://www.facebook.com/{segs[0]}"


def tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 3} - {"the", "and", "llc", "inc", "las", "vegas", "restaurant", "cafe", "bar", "grill"}


def links_in(html: str, base_url: str) -> list[str]:
    """Every link on the page: <a href>, schema.org sameAs, and any instagram/facebook URL in the text/JSON."""
    soup = BeautifulSoup(html, "html.parser")
    urls = [urljoin(base_url, a["href"]) for a in soup.find_all("a", href=True)]
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (ValueError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                same = node.get("sameAs")
                urls += [same] if isinstance(same, str) else [u for u in (same or []) if isinstance(u, str)]
                stack += [v for v in node.values() if isinstance(v, (dict, list))]
            elif isinstance(node, list):
                stack += node
    urls += URL_IN_TEXT.findall(html.replace("\\/", "/"))
    return urls


def fetch(session: requests.Session, url: str) -> tuple[str, str] | None:
    try:
        r = session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True, stream=True)
        if not r.ok:
            return None
        raw = r.raw.read(MAX_BYTES, decode_content=True)
        return raw.decode(r.encoding or "utf-8", errors="replace"), r.url
    except requests.RequestException:
        return None


def looks_like(name: str, link: str) -> bool:
    """Does this profile's name resemble the restaurant? Filters out a hotel/casino parent or a stray link."""
    parts = urlsplit(link)
    segs = [x for x in parts.path.split("/") if x]
    if "profile.php" in link:
        return True                                           # numeric page id: nothing to compare with the name
    text = segs[1] if segs and segs[0] in ("p", "pages", "people") and len(segs) > 1 else (segs[-1] if segs else "")
    if text.isdigit():
        return True
    slug = re.sub(r"[^a-z0-9]", "", unquote(text).lower())
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    if not slug or not compact:
        return False
    if any(t in slug for t in tokens(name)):
        return True
    return difflib.SequenceMatcher(None, compact, slug).ratio() >= 0.6


def pick(name: str, urls: list[str], cleaner) -> str | None:
    """The cleaned profile link (that resembles the restaurant) appearing most often on the page."""
    counts: dict[str, int] = {}
    for u in urls:
        c = cleaner(u)
        if c and looks_like(name, c):
            counts[c] = counts.get(c, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: (kv[1], -len(kv[0])))[0]


def find_socials(session: requests.Session, name: str, website: str) -> dict:
    """Returns {'instagram','facebook','source','ok'}; ok=False means the website could not be read (try again later)."""
    out = {"instagram": None, "facebook": None, "source": None, "ok": True}
    host = host_of(website)
    if host == "instagram.com" or any(host == h or host.endswith("." + h) for h in FB_HOSTS):
        # The "website" the map gave us is itself the social page: that is a free answer.
        out["instagram"] = clean_instagram(website)
        out["facebook"] = clean_facebook(website)
        out["source"] = "website-field" if (out["instagram"] or out["facebook"]) else None
        return out
    page = fetch(session, website)
    if page is None:
        out["ok"] = False
        return out
    html, final_url = page
    urls = links_in(html, final_url)
    ig, fb = pick(name, urls, clean_instagram), pick(name, urls, clean_facebook)
    source = "website" if (ig or fb) else None
    if not (ig and fb):
        for link in [u for u in dict.fromkeys(urls) if host_of(u) in BIO_HOSTS][:2]:
            bio = fetch(session, link)
            if not bio:
                continue
            bio_urls = links_in(bio[0], bio[1])
            ig2, fb2 = pick(name, bio_urls, clean_instagram), pick(name, bio_urls, clean_facebook)
            if (ig2 and not ig) or (fb2 and not fb):
                source = source or "link-in-bio"
            ig, fb = ig or ig2, fb or fb2
    out.update(instagram=ig, facebook=fb, source=source)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="Stop after trying this many restaurants")
    ap.add_argument("--workers", type=int, default=10, help="Parallel requests (default 10)")
    ap.add_argument("--retry", action="store_true", help="Look again at restaurants already checked")
    ap.add_argument("--dry-run", action="store_true", help="Show what would be found, write nothing")
    ap.add_argument("--show", type=int, default=25, help="How many example results to print (default 25)")
    args = ap.parse_args()

    with connect() as pg:
        where = "website <> ''" + ("" if args.retry else " AND socials_checked_at IS NULL")
        rows = pg.execute(f"SELECT id, name, website FROM restaurants WHERE {where} ORDER BY id").fetchall()
    rows = [(rid, name, w) for rid, name, w in rows
            if own_site(w) or host_of(w) == "instagram.com" or any(host_of(w).endswith(h) for h in FB_HOSTS)]
    if args.limit:
        rows = rows[:args.limit]
    print(f"Reading {len(rows)} restaurant website(s) for Instagram/Facebook links ({args.workers} at a time)...")
    if not rows:
        return

    session = requests.Session()
    results: dict[int, dict] = {}
    names = {rid: (name, w) for rid, name, w in rows}
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(find_socials, session, name, w): rid for rid, name, w in rows}
        for done, fut in enumerate(as_completed(futures), 1):
            rid = futures[fut]
            try:
                results[rid] = fut.result()
            except Exception:
                results[rid] = {"instagram": None, "facebook": None, "source": None, "ok": False}
            if done % 250 == 0:
                print(f"  {done}/{len(rows)} read ({time.time() - t0:.0f}s)")

    read = [r for r in results.values() if r["ok"]]
    ig = sum(1 for r in read if r["instagram"])
    fb = sum(1 for r in read if r["facebook"])
    either = sum(1 for r in read if r["instagram"] or r["facebook"])
    both = sum(1 for r in read if r["instagram"] and r["facebook"])
    unreachable = len(results) - len(read)
    print(f"\nWebsites read: {len(read)} of {len(results)} ({unreachable} could not be reached)")
    print(f"  Instagram found: {ig} ({100 * ig / max(len(read), 1):.0f}%)   Facebook found: {fb} ({100 * fb / max(len(read), 1):.0f}%)")
    print(f"  At least one: {either} ({100 * either / max(len(read), 1):.0f}%)   Both: {both}")

    examples = [(rid, r) for rid, r in results.items() if r["instagram"] or r["facebook"]][:args.show]
    for rid, r in examples:
        print(f"  {names[rid][0][:34]:34} | {r['instagram'] or '-':46} | {r['facebook'] or '-'}")
    if args.dry_run:
        print("\nDry run: nothing was written.")
        return

    with connect() as pg:
        with pg.cursor() as cur:
            # Social links aren't worth a timeline line or a new 'updated' time: skip the change-logging trigger.
            cur.execute("ALTER TABLE restaurants DISABLE TRIGGER restaurants_log_changes")
            try:
                for rid, r in results.items():
                    if not r["ok"]:
                        continue            # website was unreachable: leave it unchecked so a later run tries again
                    cur.execute(
                        "UPDATE restaurants SET instagram_url = COALESCE(NULLIF(instagram_url, ''), %s), "
                        "facebook_url = COALESCE(NULLIF(facebook_url, ''), %s), "
                        "social_source = CASE WHEN %s::text IS NOT NULL AND social_source IS NULL THEN %s ELSE social_source END, "
                        "socials_checked_at = now() WHERE id = %s",
                        (r["instagram"], r["facebook"], r["source"], r["source"], rid))
            finally:
                cur.execute("ALTER TABLE restaurants ENABLE TRIGGER restaurants_log_changes")
        pg.commit()
    print(f"\nSaved. Restaurants with a social link found: {either}.")


if __name__ == "__main__":
    main()
