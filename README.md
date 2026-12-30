# Parker Comic Server

Parker is a self‑hosted media server for comic books (CBZ/CBR). It follows a **“Filesystem is Truth”** philosophy, parsing metadata directly from `ComicInfo.xml` inside archives. Parker is currently at **Version 0.1.54 (Stable)**.

https://github.com/parker-server/parker/wiki/Getting-Started

---

## ✨ Features

- **Library Management**
  - Hierarchy: `Library → Series → Volume → Comic`
  - Rich metadata (credits, tags, page counts, colors)
  - Admin folder browser for selecting server-side library paths under `COMICS_PATH`
  - Multi-root libraries with explicit add, disable, relocate, and remove controls
  - Reading Lists, Collections, Story Arcs, Stacks, Smart Lists, Cover Murals
  - Multi-select comics to add to Stacks or Cover Murals or mark read: once one is picked, clicking any cover selects it, and shift-click selects a range
  - CBL-derived reading lists from uploaded files, direct HTTPS imports, and the DieselTech catalog
  - Volume-level `Following` for future issue tracking by run
  - Optional single-volume series shortcut to open the volume detail page directly
  - Optional volume dividers in the flat Series Issues tab to make new runs easy to spot
  - Paginated Details tabs for large series and volume metadata sets
  - Alphabet jump navigation for large library detail pages

- **User System**
  - Multi‑library access with row‑level security
  - Age-rating-aware access control
  - Comic file downloads from the issue page and OPDS, controlled by a site-wide **Allow Comic Downloads** setting plus a per-user download permission (admins can always download)
  - Admin-enforced password changes for accounts created or reset with temporary passwords
  - Sign-in lockout: after 5 wrong passwords in a row (sign-in page or OPDS Basic Auth), an account is locked for 15 minutes. Change both or turn lockout off under Settings → Security; admins can unlock an account early in Users. Every failed sign-in gets the same message, so it never reveals whether an account exists or is locked, and sessions already signed in keep working
  - Admins can deactivate an account in Users, which signs that person out and blocks sign-in and OPDS until it is turned back on
  - Anonymous Social Insights participation is enabled for new users by default, with an account-level opt-out
  - Avatar uploads
  - Site themes: each reader picks a theme (Default, Midnight, Noir, Newsprint, Light) and an accent color (Blue, Cyan, Amber, Emerald, Violet) under Account Settings → Appearance. The choice is saved to their account and shown on every page except the reader. Admins set the default theme and accent under Settings → Appearance, and can turn user themes off under Settings → Features
  - Hybrid authentication (JWT + secure cookies)

- **Notifications**
  - Navbar bell with an unread count and a dropdown of recent notifications, plus a full notifications page with mark read, remove, and clear read
  - New issues in followed volumes: after a scan, followers get one notification per volume ("3 new issues in Saga Vol 1"), only for comics they can see. A library's first scan and scans adding more than 500 issues to followed volumes are treated as bulk imports and skipped
  - A Year in Review notification from December 15 (or in January, if the server was off) for users who finished a comic that year, sent once per year
  - A What's New notification after Parker is updated, linking to a What's New page with reader-facing highlights (admin-only highlights for admins)
  - An admin notification when a newer Parker release is available, checked once a day. Turn **Check for Updates** off under Settings → Server to stop Parker contacting GitHub, which also hides the update badges on the admin dashboard and About page
  - Admin Settings deep links: `/admin/settings#server` opens a settings category and `/admin/settings#server.update_check_enabled` jumps to and highlights a single setting, so What's New entries can point straight at a new option
  - Per-user on/off choices for each kind of notification in Account Settings
  - Site-wide **Enable Notifications** setting under Settings → Features, and configurable retention for read notifications
  - Problem report notifications: admins hear about new reports (grouped into one notification on a busy day), and readers hear when their report is resolved or dismissed, with the admin's note

- **Problem Reports**
  - Readers report a problem with a comic they can open from the reader toolbar (with the current page filled in) or the comic page: bad scan, missing pages, pages out of order, won't open, wrong metadata, wrong comic, or other
  - Reporting the same kind of problem again updates the open report; readers can withdraw open reports and follow their reports on the **My Reports** page (`/user/problems`), linked from a card on the dashboard
  - Admin **Problems** page groups reports by comic and category, opens the reader at the reported page (in incognito), and resolves, dismisses or reopens one group or a selection, with an optional note for the reporter
  - Reports never change files or metadata, and Parker never closes one on its own. When a scan picks up a changed file for a reported comic, the report is flagged **File updated since report**; reports on deleted comics are kept and marked **Comic removed**, and reports from deleted accounts are kept and shown as from **Deleted user**
  - Site-wide **Enable Problem Reports** setting under Settings → Features, and a per-user **Allow reporting problems** permission in Users

- **Reader**
  - Context‑aware navigation (series, volume, lists, story arcs)
  - Context-aware Continue actions for series, volumes, reading lists, collections, and stacks
  - Manga mode (RTL), responsive double‑page spreads, `Long View`
  - Per-book reader overrides for view mode, double-page, and reading direction
  - Incognito reading sessions that avoid persisting per-book overrides
  - Zero‑latency engine with preloading and swipe navigation
  - Separate per-comic bookmarks with detour-safe resume handling
  - Smart close behavior that returns readers to the page they launched from
  - Desktop keyboard shortcut reference
  - Image inspection tools, including a rectangular magnifier

- **Discovery**
  - Netflix‑style home page with content rails
  - Anonymous aggregate social insights such as reader counts and `Popular with Others`
  - `Continue Reading`, `Jump Back In`, `Trending`, and `New from Following`
  - Pinned library rails for recently updated series from favorite libraries
  - Pinned reading lists on Home, each opening at your next unread issue with a progress bar
  - Per-user Home rail customization for reordering or hiding discovery rails
  - Admin-scheduled Featured Rails backed by Advanced Search, shown as series discovery cards with matching-issue handoffs and per-user hide controls
  - Library Timeline for character and team histories generated from embedded metadata
  - Dedicated person pages for creators with role-specific series rails and search handoffs
  - Recommendations by creator or metadata
  - Random gems, newly added series, and recently updated series with recency-aware volume covers and paginated series browsers

- **Reports Dashboard**
  - Missing Issues
  - Storage Analysis
  - Duplicate Detector
  - Metadata Health
  - Corrupt / Low Page Count

- **Administration**
  - About and admin dashboard surfaces can flag when a newer tagged Parker version is available
  - Kavita migration preview stages a database once in shared cache storage, lists every Kavita user with their importable progress so admins can choose which users to import, requires review before migration runs, and cleans expired staging files at startup
  - Docker startup compacts the SQLite database when at least a quarter of the file (and at least 50 MB) is unused, skipping with a log warning and retrying next start if disk space is short

- **Scanning**
  - Background ScanManager with priority queues and separate lanes, so short enrichment jobs (like review lookups) never wait behind library scans
  - Admin job history includes a live active queue for running and pending work, with review lookups shown on request
  - Configurable job history retention for completed and failed background jobs
  - Global cleanup repairs case-only duplicate character, team, location, and genre tags
  - Timestamp bubbling for updated series
  - Physical page count validation
  - ⚡ Parallel Thumbnail Generation (Optional)
    - Multiprocessing pipeline for thumbnails
    - Distributes image decoding, resizing, WebP encoding, and palette extraction across CPU cores
    - Dedicated writer process batches SQLite commits safely
    - On an 8‑core i7 6th gen., 3,541 comics dropped from 13m40s → 1m58s
    - Fully opt‑in via Settings; Auto = use 50% of available cores

- **Visuals**
  - Dynamic backgrounds from cover colors
  - Configurable login backgrounds with curated static covers, cover context, and solid-color previews
  - Cover Browser gallery mode with lazy-loaded manifests for very large runs
  - Admin cover picker for individual comics: choose one of the first pages, upload an image, or reset to the automatic pick
  - Cover Murals for arranging selected covers into compact source-size composite images with optional spacing, horizontal/vertical overlap, overlap stacking, and export scaling

- **Format Support**
  - Native archive support for `CBZ` and `CBR`
  - Backend image-pipeline compatibility for `AVIF`
  - Experimental backend support for `JPEG XL` (`JXL`), with browser-dependent native reading support

- **Enrichment**
  - Auto‑populated event descriptions
  - Reading time estimates
  - Opt-in external critic review summaries from ComicBookRoundup, cached lazily when an issue is viewed and fetched through the persisted job queue with rate limiting

- **Search**
  - Advanced rule‑based search builder
  - Show Advanced Search results as Issues or as Series (one card per series, with how many of its issues matched); saved searches remember the choice
  - The Advanced Search address follows the current search, so Back from a result restores it and searches can be bookmarked or shared
  - Saved searches → Smart Lists
  - Secure autocomplete
  - Omnibox: click the navbar search or press Ctrl+K for a large search panel (full screen on phones) that finds series, issues by title, creators, characters, teams, locations, collections, reading lists and stacks, with covers, filters by type, arrow-key navigation, and recently opened results
  - The Omnibox matches every typed word in any order, ignoring punctuation (e.g. "brother lono 100 bullets" finds "100 Bullets: Brother Lono"), with the closest matches listed first, and a "See all matching series" link that opens Advanced Search in Series mode

- **OPDS Support**
  - OPDS 1.2 compliant feeds
  - Paginated library and series feeds
  - Root shortcuts for Continue Reading, newly added series, and recently updated series
  - Collection and reading list feeds
  - Optional volume browsing alongside the flat series issue feed
  - Dublin Core metadata
  - Revocable per-user OPDS keys for external readers
  - JPEG cover thumbnails for reader compatibility
  - Android reader compatibility improvements
  - Account settings integration for reader key management

- **WebP Transcoding**
  - On‑the‑fly conversion for bandwidth savings
  - Smart resizing and thresholds
  - Per‑device opt‑in

---

## 🛠 Tech Stack

- **Backend:** Python 3.10+, FastAPI, SQLAlchemy, Alembic, APScheduler, Watchdog
- **Frontend:** Jinja2, Alpine.js, TailwindCSS (CDN)
- **Image Processing:** Pillow, Color Thief
- **Deployment:** Docker / Docker Compose
- **Database:** SQLite (WAL mode) with FTS5

---

## 🔒 Architecture Highlights

- **Row‑Level Security:** Users restricted to accessible libraries
- **Dependency Injection:** Security enforced via `ComicDep`, `SeriesDep`, `VolumeDep`
- **Context‑Aware Reader:** Strategy pattern for next/prev navigation
- **Soft Landing Errors:** Inline UI errors instead of hard redirects
- **Hybrid Settings:** Environment variables + DB runtime preferences

---

## 📊 Data Model

- Libraries, Series, Volumes, Comics
- Collections, Reading Lists, Stacks, Smart Lists, Cover Murals
- User access control
- Batch operations (mark read/unread, add to lists)

---

## 🚀 Getting Started

https://github.com/parker-server/parker/wiki/Getting-Started

### Local Python Environments

Parker now uses pinned dependency versions in `requirements.txt` and
`requirements-dev.txt` so local machines, Docker builds, and CI all resolve the
same package set.

When setting up a new machine or refreshing an existing virtualenv, recreate the
environment from the pinned files instead of reusing older installed packages.

Windows:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

macOS / Linux:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

If behavior differs between machines, verify both are using a freshly created
virtualenv from these pinned requirements.

### Running Without Docker

`start.bat` (Windows) and `start.sh` (macOS / Linux) set up and start Parker
from a checkout of this repository. They need Python 3.10 or newer. Each run
creates a `.venv` virtual environment if there isn't one, installs the
dependencies, updates the database with `alembic upgrade head`, and starts
Parker at `http://localhost:8000`.

On the first run the script creates `.env` from `.env.example` with a new
`SECRET_KEY`, then stops so you can set `INITIAL_ADMIN_PASSWORD` and
`COMICS_PATH`. Run it again to start Parker. On Windows, double-click
`start.bat` or run `.\start.bat`.

### Library Browser Root

The admin folder browser is scoped to `COMICS_PATH`. Docker Compose sets this to
`/comics` by default. For local Python installs, set `COMICS_PATH` in `.env` to
the local folder Parker should browse from, such as `D:\Comics` or
`C:\Users\you\Comics`.

### Docker Port Configuration

The Docker image listens on port `8000` inside the container. To change the host
port exposed by Docker Compose, set `PARKER_PORT` in `.env`; for example,
`PARKER_PORT=9000` exposes Parker at host port `9000` while the container still
uses port `8000` internally.

### Secret Key Configuration

Parker requires `SECRET_KEY` to be set before startup. The value signs login
tokens, so it must be unique per server and kept private. Generate one with:

```bash
openssl rand -hex 32
```

Put the generated value in `.env` as `SECRET_KEY=<generated value>`. Parker will
refuse to start if the key is empty or still uses a known placeholder.

### Initial Admin Bootstrap

On a new database, Parker creates the first administrator from bootstrap
environment variables instead of using a shared default password.

Set `INITIAL_ADMIN_PASSWORD` before first startup. It must be at least 8
characters and should be unique to this server. `INITIAL_ADMIN_USERNAME` is
optional and defaults to `admin`.

```env
INITIAL_ADMIN_USERNAME=admin
INITIAL_ADMIN_PASSWORD=<your initial admin password>
```

After an active administrator exists, Parker ignores these bootstrap values so
upgrades do not reset or overwrite existing accounts.

### Unlocking a Locked-Out Admin

Too many wrong passwords lock an account for a while (15 minutes by default),
and admins are no exception. The lock ends on its own, and another admin, or the
same admin on a device that is still signed in, can click **Unlock** in Users.
If neither is possible, unlock the account from the server:

```bash
docker compose exec parker python -m app.services.login_lockout --unlock admin
```

Replace `admin` with the username. This only clears the lock; it does not change
the password or turn a deactivated account back on.

### OPDS Reader Compatibility

Parker's OPDS feed serves original comic archives and preserves their file type.
Users can connect reader apps with their Parker username and a revocable OPDS
key created from Account Settings when OPDS is enabled by an administrator.
Account passwords still work for legacy setups, but OPDS keys can be revoked
without changing the main Parker password.
Reader support varies by app: some Android readers can download a CBR but fail
to open it if the archive uses RAR5 compression. In that case, use a reader with
RAR5 support or convert the file to CBZ/RAR4 at the library owner's discretion.

OPDS readers open comics by downloading them, so turning off **Allow Comic
Downloads** in Settings, or a user's download permission in Users, also stops
those users from reading through OPDS. Their feeds still list comics but leave
out the download links.

Known client behavior:

- Moon+ Reader can browse Parker OPDS catalogs and read downloaded CBZ files.
  CBR support depends on the archive's RAR version.
- Librera can browse Parker OPDS catalogs, but may not acquire/open issues when
  tapping comic entries.

### Regenerating Thumbnails

Thumbnails and the cover colors used by the Colorscape and Hybrid backgrounds
are rebuilt without rescanning files, at three levels:

- **One series:** the **Regenerate thumbnails** button on the series page.
- **One library:** the **Thumbnails** button on the library's row in
  **Admin > Libraries**, next to **Force**. It rebuilds every comic in that
  library only.
- **Every library:** the **Regenerate Thumbnails** card in **Admin > Tasks**.
  **Changed only** rebuilds comics marked as changed by a scan or by the cover
  audit's `--mark-thumbnails`. **All** rebuilds every comic.

**Force** (a force rescan) re-reads every file's metadata as well, so use the
buttons above when only covers need updating, for example after a change to the
cover sorting rules.

### Changing a Comic's Cover

Parker picks each comic's cover from its archive's page filenames. When that
pick is wrong (for example a wraparound cover, or a scanner tag that sorts first),
an admin can fix that one comic by hand. Open the comic, click **Change Cover**,
and either click one of the first 12 pages, upload a JPEG, PNG or WebP image (up
to 10MB), or click **Reset to Automatic**. The thumbnail and cover colors update
straight away.

The cover comes from the first of these that exists: an uploaded image, then the
chosen page, then the automatic pick. The page is saved by its filename in the
archive, so later changes to the cover sorting rules can't move it to another
page. If the archive is replaced and that file is no longer in it, Parker
quietly uses the automatic pick and the dialog says so.

A manual cover is kept when a rescan updates the comic, for example after its
metadata is edited, and regenerated thumbnails still use it. Like reading
progress, it is lost if the comic's file is moved, renamed or deleted, because
Parker then treats it as a different comic. Uploaded images are saved in
`storage/cover_overrides/` (`./data/cover_overrides/` on the Docker host). They
are not included in database backups. When a comic is removed, the next global
cleanup deletes its uploaded image.

### Cover Audit Tool

Parker picks each comic's cover from its archive's page filenames. To find
archives where that pick could be wrong and deserves a manual look, run the cover audit inside the
container:

```bash
docker compose exec parker python -m app.services.cover_audit
```

It reads every `.cbz`/`.cbr` under `COMICS_PATH` (or the folders you pass as
arguments) without changing anything, and writes the flagged archives to
`storage/cover_audit.csv` (`./data/cover_audit.csv` on the Docker host). Each row
lists the chosen cover, the first page by plain filename order, why the cover
was chosen, and one or more flags:

- `reordered`: the cover is not the first page by plain filename order
- `multiple_cover_candidates`: more than one page looks like a cover
- `cover_in_stray_folder`: the cover sits in a tiny folder apart from the rest of the pages
- `no_pages` / `unreadable`: the archive has no images or could not be opened

To check which covers an update changes, save a snapshot of every cover
before updating Parker, then compare against it afterwards:

```bash
docker compose exec parker python -m app.services.cover_audit --snapshot storage/covers_before.csv
```

```bash
docker compose exec parker python -m app.services.cover_audit --compare storage/covers_before.csv
```

The compare run writes `storage/cover_changes.csv` with each archive whose cover
changed, showing the cover before and after. Archives added or removed between
the two runs are not listed.

To test cover sorting changes without access to the library, save every
archive's file list once (filenames only, about 110 bytes per archive, gzipped):

```bash
docker compose exec parker python -m app.services.cover_audit --save-pages storage/pages.jsonl.gz --snapshot storage/covers.csv
```

On any machine with the code, `--replay` then runs the audit on those saved
file lists in seconds, without opening archives. Add `--compare` to list every
archive whose cover a change would move:

```bash
python -m app.services.cover_audit --replay storage/pages.jsonl.gz --compare storage/covers.csv
```

To check flagged covers by eye, build a contact sheet from a finished report.
This doesn't rerun the audit; it only reads a few pages from each flagged archive:

```bash
docker compose exec parker python -m app.services.cover_audit --contact-sheet storage/cover_audit.csv
```

Open `./data/cover_audit_sheet/index.html` on the Docker host in a browser. Each
flagged archive shows its chosen cover (outlined) next to the pages it might
have picked instead, with the most likely wrong picks first. Filter by flag,
tick **Wrong cover** on bad picks (ticks are remembered in that browser), then
use **Copy wrong covers** to get the list of archives and covers to report.

The contact sheet can also show a `cover_changes.csv` from `--compare`, with each
new cover next to the previous one, so you can check what a sorting change moved
before regenerating thumbnails:

```bash
docker compose exec parker python -m app.services.cover_audit --contact-sheet storage/cover_changes.csv
```

That sheet is written to `storage/cover_changes_sheet/`.

To regenerate just the comics whose cover changed, not the whole library, mark
them and then click **Changed only** on the **Regenerate Thumbnails** card in
**Admin > Tasks**:

```bash
docker compose exec parker python -m app.services.cover_audit --mark-thumbnails storage/cover_changes.csv
```


## 📌 Roadmap
- Improve Documentation
- Expanded OPDS support
- Localization
- Enhanced WebP transcoding pipeline (JXL, AVIF to WebP)
- Additional unit test coverage
- Migration tooling improvements
- Light metadata editing with file writeback (Tentative)

## 🤝 Contributing
Parker is early‑stage but stable. Contributions are welcome!
Please check the issues list for open tasks, or propose new features via pull requests.

## 📜 License
MIT License
