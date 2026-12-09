# Background Process Scope

## Status

Planned. Not started. Written 2026-12-08, alongside the 0.1.52 fixes for the watcher and scheduler cross-worker bugs (#198, #199). Proposed to start after the async route conversion finishes (see [Rollout](#rollout)).

## Goal

Run Parker's background services (library watcher, job queue workers, scheduler) in one dedicated process, separate from the web workers, inside the same container:

```
entrypoint.sh
  └─ python -m app.serve                 launcher: starts both, forwards signals, restarts a crashed background process
       ├─ python -m app.background       watcher, job queue lanes, scheduler, startup jobs
       └─ uvicorn app.main:app --workers 4   web only: no singletons, no lock election
```

Web workers only read and write the database. Anything the background process needs to know reaches it through the database or a signal file, never through an in-process call.

## Why

Today every uvicorn worker races for `scheduler.lock` at startup, and the winner runs the background services as well as serving pages. Every worker imports the same service singletons, so a route can call `library_watcher.refresh_watches()` or `scheduler_service.reschedule_jobs()` and silently act on a copy that never runs. That is how two bugs went unnoticed until 0.1.52:

- Library edits that landed on 3 of the 4 workers never reached the watcher (#198).
- Task interval changes that landed on 3 of the 4 workers never reached the scheduler (#199).

0.1.52 fixed both by making the running service re-read the database every 60 seconds. That works, but nothing stops the next feature from making the same mistake. With a separate process, the singletons are not running in any web worker at all, so the mistake is obvious when it's made.

Other gains:

- The worker that wins the lock no longer serves pages while running scans and thumbnail jobs, so 1 in 4 page requests stops competing with background work for the same Python process.
- A failure starting a background service is visible instead of silent (see [Current Bug: Silent Startup Failure](#current-bug-silent-startup-failure)).
- The startup code in `app/main.py` gets simpler: web workers have one job.

## Non-Goals

- No new dependencies: no Celery, Redis, supervisord, s6 or tini. The launcher is a small Python module.
- No second container. Self-hosters keep one container and one `docker compose up`.
- No change to the job queue schema or how jobs are claimed. It is already database-backed and works from any process.
- No change to how scans and thumbnail jobs use their own process pools and writer processes.
- Not moving work that web requests currently run inline (series thumbnail regeneration via `BackgroundTasks`, manual backup, reading list description refresh). Each could become a queued job later; see [Follow-Ups](#follow-ups).

## How It Works Today

`app/main.py` `lifespan()` runs in every web worker:

1. Every worker: create storage folders, clean up expired Kavita staging previews, bootstrap the admin and default settings, set up logging.
2. Every worker tries `portalocker.lock(scheduler.lock, LOCK_EX | LOCK_NB)`. The winner (the "manager"):
   - logs the version and build commit, runs storage diagnostics, refreshes query planner statistics if missing
   - starts `library_watcher`, `scan_manager` (library and enrichment lanes) and `scheduler_service`
   - starts a thread for startup notifications (What's New, update check, notification checks)
3. On shutdown the manager stops the three services and releases the lock.

`entrypoint.sh` runs migrations, compacts the database if needed, bootstraps the admin and default settings, then `exec uvicorn app.main:app --workers 4`.

### What already works across processes

| Concern | Mechanism | Since |
| --- | --- | --- |
| Queuing jobs (scan, thumbnail, cleanup, metadata, external reviews) | `scan_manager.add_*` insert `scan_jobs` rows; lane workers poll every 2 s | job manager work |
| Reading job state for the admin pages | `scan_jobs` table | job manager work |
| Settings changes | `invalidate_settings_cache()` writes `cache/settings.cache.token`; every process checks it every 0.5 s | earlier |
| Watched libraries and roots | Watcher re-reads the database every 60 s | 0.1.52 |
| Task intervals | Scheduler `interval_sync` job re-reads them every 60 s | 0.1.52 |
| ComicBookRoundup rate limit | In-memory, correct because only one process runs the enrichment lane | job manager work |

So the move is mostly about where things start, not about how routes talk to them.

### Route calls into background singletons

From a scan of `app/` on 2026-12-08:

| Call | Where | After the move |
| --- | --- | --- |
| `scan_manager.add_task`, `add_thumbnail_task`, `add_metadata_rehydrate_task`, `add_cleanup_task`, `add_external_review_task` | `api/libraries.py`, `api/tasks.py`, `api/comics.py` (6 calls) | Unchanged: database inserts |
| `library_watcher.refresh_watches()` | `api/libraries.py` (7 calls) | Replaced by a wake signal (Phase 2); a no-op in web workers until then |
| `scheduler_service.reschedule_jobs()` | `api/settings.py` (1 call) | Replaced by a wake signal (Phase 2); a no-op in web workers until then |

No other module calls into the three services, and nothing outside `main.py` checks for the manager lock.

### Current bug: silent startup failure

The manager block in `lifespan()` ends in a bare `except:` meant for "another worker holds the lock". It also catches any error raised while starting the services. If one fails, the worker logs "could not acquire lock", skips the remaining services, and keeps holding the lock, so no other worker takes over. Parker then runs with no watcher, job queue or scheduler, and the log points the wrong way. Before 0.1.52, a watched library folder that was missing at startup triggered exactly this. Phase 0 fixes it in either mode.

## Design

### `app/background.py`

- `start_services()` / `stop_services()`: everything the manager block does today, moved out of `main.py`. Each service starts in its own `try`, and a failure is logged at ERROR with its traceback, so one broken service doesn't stop the others.
- `main()` for `python -m app.background`:
  1. Set up logging the same way the web workers do, with "background" in the startup line.
  2. Take `scheduler.lock`. If it's held, log that another background process is running and exit with a distinct code, so a stray second copy can never run a second enrichment lane or scheduler.
  3. `start_services()`, then wait for SIGTERM or SIGINT (Ctrl+C or Ctrl+Break on Windows).
  4. `stop_services()`, release the lock, exit 0.
- A heartbeat thread writes `cache/background.heartbeat` (pid, version, start time, last beat) every 15 s. It's a file rather than a database row, so it never competes with scan writers for SQLite's single write lock (the same reasoning as `job-liveness-heartbeat-scope.md`).

### `app/serve.py` launcher

`python -m app.serve [uvicorn options]`, for example `--host 0.0.0.0 --port 8000 --workers 4`, or `--reload --port 8123` for development.

- Starts `python -m app.background`, then `python -m uvicorn app.main:app` with the given options, as child processes.
- Sets `PARKER_BACKGROUND=external` for the uvicorn child, which tells web workers to skip lock election and not start any services.
- On SIGTERM or SIGINT: forwards it to both children, waits up to 8 s (inside Docker's default 10 s stop timeout), then kills what's left.
- If the background child exits unexpectedly: logs it and restarts it after 1, 2, 4, 8, 16 s. If it dies 5 times within 5 minutes, the launcher stops uvicorn and exits non-zero, so Docker's `restart: unless-stopped` restarts the container.
- If uvicorn exits: stops the background child and exits with uvicorn's exit code.

### Web workers

- With `PARKER_BACKGROUND=external`: `lifespan()` does only the per-worker setup. No lock, no services.
- Without it (plain `uvicorn app.main:app`, as some non-Docker installs may run it): today's embedded mode, with the lock election and `start_services()`. See [Decision 3](#decisions-needed).

### Wake signal (Phase 2)

0.1.52's 60 s re-read means an edit saved by a web worker can take up to a minute to reach the background process. To make it immediate without polling the database more often, reuse the settings cache pattern:

- `app/core/background_signal.py` gets `notify_background(reason)`, which writes a new token to `cache/background.wake`.
- The background process checks the file every second (one `stat`, no database access). When the token changes, it runs the watcher sync and the scheduler interval sync straight away.
- The library routes' 7 `refresh_watches()` calls and the settings route's `reschedule_jobs()` call become `notify_background(...)`.
- The 60 s re-reads stay as a safety net.

### Health and visibility

- `/health` stays web-only, since Docker uses it to decide whether the web side is up.
- The admin Jobs page shows a warning when `background.heartbeat` is more than 2 minutes old: "Background services are not running: scans, the library watcher and scheduled tasks are paused." This also catches the silent startup failure in embedded mode.
- Every startup log line says which role the process has (web or background) and its PID.

## Local Development and Tests

- `.claude/launch.json` and the README switch to `python -m app.serve --reload --port 8123`. `--reload` is passed through to uvicorn only; restart the launcher to pick up changes to background code. Whether the launcher should also reload the background process is [Decision 4](#decisions-needed).
- Plain `uvicorn app.main:app --reload` keeps working in embedded mode while that mode exists.
- `tests/conftest.py` already replaces the services' `start`/`stop` with mocks. Web tests won't need that once web workers stop starting services, but they keep it while embedded mode exists.
- New tests:
  - `app.background`: lock refusal, start and stop order, one failing service doesn't stop the others, heartbeat written.
  - `app.serve`: signal forwarding, background restart and backoff, exit when uvicorn exits. These use small fake child commands, not Parker itself.
  - `lifespan()`: no lock and no services with `PARKER_BACKGROUND=external`.
  - An opt-in integration test (marked slow, skipped by default) that starts the launcher with 4 workers on a scratch database and checks a library edit and an interval change reach the background process. It's based on the reproduction scripts used for #198 and #199.

## Risks

- **Windows signals.** Development is on Windows, where SIGTERM forwarding doesn't exist. The launcher has to start children in their own process group and send `CTRL_BREAK_EVENT`, and the background process has to treat it like SIGTERM. Test this early, in Phase 1.
- **Shutdown time.** Stopping the job lanes waits up to 5 s per lane, plus the observer's join. Measure a real shutdown with a scan running; if it's close to 10 s, add `stop_grace_period: 20s` to `docker-compose.yml`.
- **Direct-uvicorn installs.** Anything that starts Parker with `uvicorn app.main:app` instead of the image's entrypoint (the wiki's Getting Started, unRAID templates, custom compose `command:` overrides) would lose its background services if embedded mode were removed. Embedded mode stays until this is checked (Decision 3).
- **One more process.** Roughly one extra Python interpreter's memory. The web workers that no longer run services shrink a little.
- **Overlap with the async conversion.** Phase 2 changes the same `refresh_watches()` lines in `api/libraries.py` that 0.1.53 converts. Do Phase 2 after the conversion batches merge.

## Rollout

One change per release, as with the async conversion. Proposed after 0.1.56 (the last conversion batch, the CBL and upload rework):

| Phase | Release | Change | Behavior change |
| --- | --- | --- | --- |
| 0 | 0.1.57 | Move manager startup and shutdown into `app/background.py`. Replace the bare `except:` with `portalocker.LockException`, and start each service in its own `try`. Add the heartbeat file and the admin Jobs warning. | Only the startup failure fix and the warning. Still embedded. |
| 1 | 0.1.58 | Add `python -m app.background`, `python -m app.serve` and `PARKER_BACKGROUND=external`. `entrypoint.sh` uses the launcher only when `PARKER_PROCESS_MODE=separate`. | None by default. Soak by setting the variable on your own server. |
| 2 | 0.1.59 | `entrypoint.sh` uses the launcher by default (`PARKER_PROCESS_MODE=embedded` opts out). Add the wake signal and replace the route calls. Update the README, the wiki and `launch.json`. | Docker installs run the separate process. |
| 3 | Later | Depending on Decision 3: remove embedded mode, or keep it as the fallback for direct-uvicorn installs. | Depends on the decision |

The silent startup failure fix in Phase 0 is small and independent. It could ship earlier as a bug fix if waiting until 0.1.57 is too long (Decision 1).

## Decisions Needed

1. **When to fix the silent startup failure.** With Phase 0 in 0.1.57, or earlier on its own? It's a few lines in `main.py` plus a test.
2. **When the background process crashes repeatedly.** Restart it with backoff while the web side keeps serving (proposed), or exit the container on the first crash and let Docker restart everything?
3. **Embedded mode long term.** Remove it after Phase 2 (simplest code, but direct-uvicorn installs must switch to `python -m app.serve`), or keep it as an automatic fallback when no launcher is used (two startup paths to maintain, both correct since 0.1.52)?
4. **Reload in development.** Pass `--reload` to uvicorn only (proposed), or have the launcher also restart the background process when `app/` changes? `watchfiles` is already installed through `uvicorn[standard]`, so this needs no new dependency.
5. **Web worker count.** Keep 4, or make it a `PARKER_WEB_WORKERS` variable now that the background process doesn't take one of them?

## Follow-Ups

Separate from this plan, but easier once there's a dedicated background process:

- Series thumbnail regeneration (`api/series.py`) runs `ThumbnailService` inside a web worker via `BackgroundTasks`. It could be a queued thumbnail job like the library-wide one.
- Manual backup (`POST /api/tasks/backup`) and reading list description refresh run inline in the request. They could be queued jobs reporting through the Jobs page.
