# Phoenix POS lead collector

Finds restaurants in Las Vegas from free map APIs (**Geoapify**, **TomTom** and **OpenStreetMap**,
with **Google Places** and **Apple Maps** as optional extras), merges them, and writes one row per restaurant to **Google Sheets** (and a CSV). The sheet
has sales columns (Status, Assigned To, Last Contact, Next Step, Notes), so it works as a
simple CRM until we move the data into a real one.

Proof of concept: restaurants only, Las Vegas only, free tiers only.

## How it works

```
sweep the area block by block  ->  store in data/leads.db  ->  merge sources  ->  CSV / Google Sheet
```

1. **Sweep.** The area is covered with a grid of blocks (4 km for Geoapify and TomTom, 2 km for
   Google, 1 km for Apple, 8 km for OpenStreetMap).
   Each block is searched for restaurants. Google returns at most 20 results per search, so a block
   that returns 20 is split into 4 smaller blocks and searched again, down to about 75 m. A block
   that is still full at that size (a casino food court, for example) gets one Text Search, which
   returns up to 60 results. This is the API version of "street by street": every part of the area
   gets searched, and busy parts get searched more finely.
2. **Resume.** Progress is saved after every block. If a run stops (free-tier guard, Ctrl+C,
   quota), running the same command again continues where it left off.
3. **Merge.** Results from different sources count as the same restaurant when they are within
   about 100 m of each other and have matching names. Google's data wins where sources disagree;
   OpenStreetMap fills in phone, website, hours and cuisine where Google has none. Permanently
   closed places are left out.
4. **Export.** Re-exporting updates the data columns, appends new restaurants at the bottom, and
   **never overwrites** the sales columns, extra columns the team added, or rows typed in by hand.

## The sheet columns

| Column | From | Notes |
|---|---|---|
| Name, Address, City, ZIP | all sources | |
| Cuisine | Google, else OpenStreetMap | e.g. "Thai Restaurant" |
| Phone, Website, Hours | Google (`--fields full`), else OpenStreetMap | Apple's API has no phone or website |
| Rating, Reviews, Price | Google, `--fields full` only | |
| Business Status | Google | Operational / Closed Temporarily |
| Google Maps, Apple Maps, OpenStreetMap | links | |
| Found On | | which sources found it, e.g. Google + OpenStreetMap |
| Status, Assigned To, Last Contact, Next Step, Notes | the sales team | Status is a dropdown: New, Contacted, Interested, Demo Booked, Won, Lost, Not a Fit |
| Google Place ID, Apple Place ID, OSM ID, First Seen, Last Updated | | used to match rows on re-export |

## Free tiers and what they cover

| Source | Free allowance | Catch |
|---|---|---|
| **Geoapify** (recommended) | 3,000 credits/day (1 credit per 20 restaurants found) | **No card.** Business use and storing results are allowed. OpenStreetMap-based data; credit "Powered by Geoapify" |
| **TomTom** (recommended) | 2,500 searches/month, up to 100 restaurants each | **No card.** Usually has phone and website. TomTom calls the free tier an evaluation: check their terms before relying on it commercially |
| Google Places, `--fields basic` (name, address, map link) | 5,000 searches/month | A billing account (card on file) is required even for free use |
| Google Places, `--fields full` (+ phone, website, rating, hours, price) | 1,000 searches/month | Same |
| OpenStreetMap (Overpass API) | Free, no key, no account, no card | Volunteer-mapped: misses some restaurants, phones often blank. The free public servers are sometimes overloaded; the tool tries mirrors, and if all are busy just run it again later |
| Apple Maps Server API (optional) | 25,000 calls/day | Needs an Apple Developer account with a Maps ID and key. Apple ties the quota to a Developer Program membership, which is a paid yearly program: check before paying |

Each search returns up to 20 restaurants. The tool **stops by itself** a little under each free
allowance (950 of 1,000, 4,900 of 5,000, 24,000 of 25,000) unless you pass `--allow-paid`. It can
only count its own calls, so also set a hard cap in Google Cloud (setup step 3).

Rough sizes: the Strip + Downtown test area starts at 24 Google blocks, and the whole valley at 484
blocks before busy blocks are split. The valley with `--fields full` will probably need more than one
month's 950 requests; the sweep pauses at the guard and continues next month. The exact count is
only known after a first run, so start with `--max-requests 50`.

## Setup (Windows)

Use Python 3.12 through the `py` launcher. On this PC, plain `python` is Inkscape's copy, which
cannot make HTTPS calls.

```powershell
cd C:\Users\zelda\Desktop\phoenix-leads
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Then fill in `.env`. The two free sources need only a sign-up, no card:

- **Geoapify:** sign up at [myprojects.geoapify.com](https://myprojects.geoapify.com), create a project, copy its API key into `GEOAPIFY_API_KEY`.
- **TomTom:** sign up at [developer.tomtom.com](https://developer.tomtom.com), open the Dashboard, copy the API key into `TOMTOM_API_KEY`.
- **OpenStreetMap** needs nothing.

The rest is optional:

1. **Google Places API key**
   - In [Google Cloud console](https://console.cloud.google.com/), create a project and attach a billing account.
   - Enable **Places API (New)**.
   - Create an API key under APIs & Services > Credentials. Restrict it to Places API (New).
   - Put it in `GOOGLE_PLACES_API_KEY`.
2. **Apple Maps** (optional, needs a paid Apple Developer membership; skip it and the tool runs with Google + OpenStreetMap. OpenStreetMap needs no setup at all)
   - At [developer.apple.com/account](https://developer.apple.com/account), find your Team ID under Membership.
   - Create a Maps ID under Identifiers.
   - Create a key with the MapKit JS service configured for that Maps ID, and download the `.p8` file (you can download it only once).
   - Save it in `secrets/` and fill in `APPLE_TEAM_ID`, `APPLE_KEY_ID` and `APPLE_PRIVATE_KEY_PATH`.
3. **Safety cap.** In Google Cloud, set a daily request quota on Places API (New) (APIs & Services > Places API (New) > Quotas) and a budget alert at $1. That is the hard backstop if the key is ever used elsewhere.
4. **Google Sheets**
   - In the same project, enable the **Google Sheets API**.
   - Create a service account (IAM & Admin > Service Accounts), add a JSON key, and save it as `secrets/service-account.json`.
   - Create a sheet and share it with the service account's email (it ends in `iam.gserviceaccount.com`) as **Editor**.
   - Put the long ID from the sheet URL in `GOOGLE_SHEET_ID`.

`.env`, `secrets/`, `*.p8`, `data/` and `out/` are in `.gitignore`, so keys and collected data are never committed.

## Running it

```powershell
$py = ".\.venv\Scripts\python.exe"

# Try the whole flow offline with made-up "SAMPLE" restaurants (no keys needed)
& $py -m phoenix_leads collect --source mock
& $py -m phoenix_leads --db data/demo.db export --csv out/demo-leads.csv

# See areas, then how big a sweep is (no API calls)
& $py -m phoenix_leads areas
& $py -m phoenix_leads collect --source all --area strip-downtown --dry-run

# Real run: a small first test, then the rest of the area
& $py -m phoenix_leads collect --source geoapify --area strip-downtown
& $py -m phoenix_leads collect --source tomtom --area strip-downtown
& $py -m phoenix_leads collect --source osm --area strip-downtown      # free, no key needed
& $py -m phoenix_leads collect --source google --area strip-downtown --max-requests 50
& $py -m phoenix_leads collect --source all --area strip-downtown

# Progress and free-tier usage
& $py -m phoenix_leads status

# Write the leads to out/leads.csv and the Google Sheet
& $py -m phoenix_leads export --sheet
```

Other options:
- `--fields basic` covers more ground for free but has no phones.
- `--area las-vegas-valley` sweeps the whole valley.
- `reset-sweep` starts a sweep over (places already found are kept).
- `--help` on any command lists all options.

Run `export --sheet` when nobody is typing in the sheet: it rewrites the tab in one go.

## Adding cities or business types later

- **Areas:** add a box to `AREAS` in `phoenix_leads/config.py` (south, west, north, east).
- **Business types:** add an entry to `CATEGORIES` with the Google place type, the Apple category and the OpenStreetMap tags (e.g. `bar` / `Nightlife` / `amenity=bar`).

## Before this becomes the real lead database

- **Storage terms.** Google's Places policies allow storing place IDs indefinitely and coordinates for
  up to 30 days. They list saving business names and addresses outside Google's services as a
  prohibited use. Apple's terms have similar limits. That is fine for a test, but the company
  should read both terms before treating this sheet as a permanent database. The compliant pattern
  is to keep place IDs and re-fetch details when needed, or to use a source that allows storage,
  such as OpenStreetMap or a licensed lead list.
- **OpenStreetMap credit.** OpenStreetMap data is free to keep and reuse under the ODbL licence, as long as
  it is credited "(c) OpenStreetMap contributors". If the data is shared outside the company, keep that credit with it.
- **Not yet tested against the live APIs.** Requests are built from the official docs and checked
  by unit tests with recorded-style responses. The first real run with keys is the live test. Watch
  the first few blocks of output.

## Project layout

```
phoenix_leads/
  config.py          areas, categories, free-tier limits
  geo.py             grid blocks and distances
  scanner.py         block-by-block sweep with splitting and resume
  sources/           geoapify.py, tomtom.py, openstreetmap.py, google_places.py, apple_maps.py, mock.py
  merge.py           combines Google, Apple and OpenStreetMap results into leads
  export.py          CSV + Google Sheets (keeps the sales columns)
  db.py              SQLite store, progress, usage counter
tests/               unit tests (run: .\.venv\Scripts\python.exe -m pytest)
```
