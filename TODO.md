# Parker TODO

This file captures follow-up work that should not get lost between releases.

## Technical Debt

- Evaluate whether Parker needs a library-level publication or visibility flag.
  Context: Parker already has per-user library access and age restrictions, and disabled library roots intentionally do not hide existing catalog content. A separate "published to users" concept could be useful for staging imports, repairing messy libraries, temporarily parking archive/offline libraries, or keeping test libraries admin-only, but its real-world frequency is uncertain.
  Follow-up goal: If actual admin workflows show a need for this, design it deliberately as a library-level publication state rather than overloading root activity or access permissions.
  Candidate direction: Admins always see hidden/unpublished libraries, while non-admin user-facing surfaces exclude them regardless of assigned library access or age eligibility. Scans, watchers, maintenance, and admin reports would continue to operate unless separately disabled.
  Guardrail: Treat this as a possible future feature, not a committed roadmap item. It would touch nearly every user-facing query and route, so do not sneak it into root lifecycle work without a dedicated design pass.

- Consider per-user blocked genres and tags for parental controls, if users ask for it.
  Context: Age restrictions only read a comic's own `AgeRating`. With `allow_unknown_age_ratings` on, a comic with no `AgeRating` but `Genre: Adult` is still shown to a restricted user. Kavita fills this gap with "Age Rating Mapping", which infers and stores a rating from genres and tags. That conflicts with Parker's rule that the files are the source of truth, because the stored rating can drift from what the file says.
  Candidate direction: A per-user list of blocked genres and tags (a JSON column on `User`, a field on the admin users page), applied as one more condition in the existing restriction helpers in `app/core/comic_helpers.py`. It is access policy, not metadata: nothing is written to the comic and its age rating stays what the file says. An optional read-only admin report of comics with no `AgeRating` whose genres or tags suggest mature content could also nudge admins to fix the files.
  Guardrail: Do not build it on spec. No user has asked for it, and properly tagged libraries are already covered by `max_age_rating`. Never store an inferred age rating on comics or series.

- Consider a daily admin notification for account lockouts, if admins ask for it.
  Context: Since 0.1.53, accounts lock after repeated wrong passwords (`app/services/login_lockout.py`). Admins see a "Locked until" badge and an Unlock button in Users, and every failed sign-in is logged with username, IP and reason. There is no notification, on purpose: one per lock would be noisy, because an OPDS reader with a stale saved password re-locks its user every time the lockout ends, and bots guessing `admin` on an internet-facing server would fire constantly.
  Candidate direction: One grouped notification a day, like busy-day problem report notifications ("3 accounts were locked today: alice (4 times), bob, admin"), behind a Security setting that is off by default.
  Guardrail: Do not build it on spec, and never send one notification per lock.

- Phase out account passwords for OPDS in favour of OPDS keys (planned, from 0.1.54 at the earliest).
  Context: OPDS Basic Auth accepts either the account password or a revocable OPDS key (`app/api/opds_deps.py`). A password saved in a reader app is often stored in plain text and sent with every request, sometimes over plain HTTP, and it unlocks the whole web UI (and the admin area for an admin). OPDS is also the easiest place to guess passwords, an old saved password keeps re-locking its user under the 0.1.53 lockout, and every password change or forced reset silently breaks the user's reader apps. Keys go in the same password field, so every reader app already supports them.
  Stage 1: Add an "Allow account passwords for OPDS" setting under Settings > Security, on by default. Log when a password is used over OPDS, and make keys easier to set up on the OPDS keys page (copy buttons, maybe a QR code for phone apps).
  Stage 2: Record when each user last signed in to OPDS with a password and show it in Admin > Users, so admins know who to move to keys before switching passwords off.
  Stage 3: Turn the setting off for new installs. A later release asks existing admins to turn it off, with a What's New entry linking to the setting.
  Guardrail: Never remove password sign-in for OPDS outright or turn it off for existing installs without the admin choosing to: that would break every reader app already set up. Keep it as a setting.

- Keep an eye on stack list detail page scale before it becomes a usability problem.
  Context: `app/templates/pull_lists/detail.html` currently renders a full list in one view, which is fine for normal stack sizes and likely more important to watch than the stack index page.
  Follow-up goal: If real users start building unusually large stacks, consider pagination, filtering, or virtualization for list contents before the detail view becomes heavy to use.
  Guardrail: Treat this as a usage-driven optimization, not a default roadmap item, unless real list sizes or UX complaints justify it.

- Keep an eye on smart filter scale before the search load menu gets crowded.
  Context: Smart filters currently surface mainly in the dashboard management table and the shared "Load" dropdown on `app/templates/search.html`, where they sit alongside saved searches.
  Follow-up goal: If users start accumulating enough smart filters that discovery or loading becomes awkward, improve those surfaces before adding heavier API pagination.
  Candidate direction: Start with a bounded scroll area and/or lightweight client-side filtering in the search load menu, then revisit whether the dashboard table needs search, sorting, or pagination based on real usage.
  Guardrail: Treat this as a usage-driven UX refinement, not a release-blocking task, unless real list counts or complaints show the current UI is straining.

- Expand the admin diagnostics support snapshot after it has seen a few real support incidents.
  Context: The current snapshot is intentionally lean and already covers startup status, runtime mode, database path/sizes, counts, configured-library samples, and the comics-path probe.
  Follow-up goal: Only add more fields if they repeatedly save support back-and-forth in real reports.
  Likely v2 additions:
  Recent scan job summary (last few jobs, status, timestamps, error text).
  Library detail summary (`last_scanned`, `is_scanning`, maybe a few more library rows than the current sample).
  Key request/runtime settings that commonly affect support cases (`base_url`, selected proxy-related settings, maybe a few safe env-derived values).
  Light filesystem health checks for storage/cache/cover directories.
  Guardrails: Avoid secrets, tokens, full env dumps, or overly large payloads.

- Revisit the startup diagnostics mismatch heuristic for true first-run versus rebuilt-storage scenarios.
  Context: The current warning logic is much more useful than before, but we lost the original reporter's environment after they rebuilt from scratch, so we no longer have a live repro to interrogate.
  Current risk: A fresh install with a valid comics mount and no configured libraries can still look superficially similar to a "wrong storage directory" situation.
  Follow-up goal: Reassess the signals used for `storage_mismatch_suspected` once we have another real-world report or a better synthetic repro, and tune the messaging so first-run onboarding is not mistaken for a broken upgrade.

- Plan a replacement for ColorThief before Pillow 14.
  Context: Full pytest coverage currently emits `DeprecationWarning` from `colorthief==0.2.1` because it calls Pillow's deprecated `Image.Image.getdata`, which is scheduled for removal in Pillow 14 on 2027-10-15.
  Follow-up goal: Decide whether to replace ColorThief, patch/vendor the small palette extraction path, or move Parker's palette generation to a maintained Pillow-based quantization approach before upgrading to Pillow 14.
  Guardrail: This is not a `0.1.24` release blocker while Parker remains pinned to Pillow 12.x and tests pass.

- Add a health check for background job worker threads (after external review jobs land).
  Context: `ScanManager.start()` runs once at startup and starts one worker thread per lane (`JOB_LANES`). Each lane's loop catches `Exception`, but a thread can still die in rare cases (for example, `db.close()` raising inside the loop's `except` block, or a `BaseException` escaping). Nothing notices or restarts a dead lane today; this was equally true of the old single worker thread. See `docs/background-job-manager-scope.md`.
  Follow-up goal: Periodically check `scan_manager.worker_threads` from the scheduler (same lock-owning process) and log loudly when a lane's thread is dead, and/or restart just that lane.
  Guardrail: Do not restart lanes through `start()`. Its `_recover_interrupted_jobs()` marks every `RUNNING` job failed, which would fail jobs that a healthy lane is still running. A per-lane restart must skip recovery or limit it to that lane's job types.

- Convert routes that never await from `async def` to plain `def`.
  Context: 178 `async def` functions under `app/` never awaited anything (re-counted 2026-11-08), and at least 121 of them make blocking database calls on the event loop, the pattern behind the 0.1.45 cover gallery outage. 0.1.45 fixed only the outage paths (auth checks, password-change middleware, file endpoints). 0.1.50 converts `pages.py` and the series, comics, volumes, progress and reader APIs; 0.1.51 converts `opds.py`; 0.1.53 converts the libraries and users APIs and quick search; 0.1.55 converts the admin pages and the reports, jobs, tasks and stats APIs. See `docs/async-route-conversion-scope.md` for the audit, the batches done and left, and checks.
  Follow-up goal: Convert them in batches, busiest pages first, and rework the 7 admin-only CBL and upload routes that await HTTP or file reads but also hold or use a database connection on the event loop.
  Guardrail: Plan it as its own release. Check any converted function that changes module- or class-level state, since it will run in threads at the same time as other requests. Re-run the scan before starting, since the counts drift as routes are added.
