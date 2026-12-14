import os
import multiprocessing
import threading
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import HTTPException
from jose import JWTError, jwt
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import portalocker

from app.core import setting_keys
from app.core.settings_loader import get_system_setting
from app.core.security import (
    get_redirect_url,
    is_password_change_known_not_required,
    remember_password_change_not_required,
)
from app.core.build_info import get_build_commit_hash
from app.core.templates import templates
from app.database import engine, Base
from app.config import settings, debug_print_settings
from app.database import SessionLocal, refresh_query_planner_statistics
from app.logging import log_config
from app.models.user import User
from app.services.admin_bootstrap import AdminBootstrapError, ensure_initial_admin
from app.services import kavita_migration_staging
from app.services.settings_service import SettingsService
from app.services.scheduler import scheduler_service
from app.services.scan_manager import scan_manager
from app.services.startup_diagnostics import log_startup_diagnostics
from app.services.notifications import run_notification_checks, run_startup_producers


from app.services.watcher import library_watcher

# API Routes
from app.api import libraries, comics, reader, progress, series, volumes, search, bookmarks
from app.api import reading_lists, collections, cbl_sources, cbl_catalog
from app.api import auth, users, saved_searches, smart_lists
from app.api import tasks, jobs, stats, settings as settings_api
from app.api import pull_lists, cover_murals
from app.api import reports
from app.api import migration
from app.api import batch
from app.api import home
from app.api import insights
from app.api import timelines
from app.api import people
from app.api import promoted_rails
from app.api import notifications
from app.api import problem_reports

# Frontend Routes (HTML)
from app.routers import pages, admin

# OPDS Routes
from app.routers import opds

# Setup logging
#logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logger = log_config.setup_logging("INFO")


def _run_startup_notifications() -> None:
    try:
        with SessionLocal() as notifications_db:
            run_startup_producers(notifications_db)
            run_notification_checks(notifications_db)
    except Exception as exc:
        logger.warning("Startup notification work failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):


    # --- 1. GLOBAL SETUP (Run on ALL Uvicorn Workers) ---
    # Keep this OUTSIDE the guard so every worker process gets configured logging.
    # If we don't do this, workers will fall back to default console logging.

    # Silence Uvicorn's default access logger to reduce noise
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    # Ensure directories exist (Safe to run multiple times)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    Path("storage/database").mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    settings.cover_dir.mkdir(parents=True, exist_ok=True)
    settings.avatar_dir.mkdir(parents=True, exist_ok=True)
    settings.cbl_dir.mkdir(parents=True, exist_ok=True)
    kavita_migration_staging.cleanup_expired_staged_previews(nonblocking=True)

    # -- Init DB defaults when necessary (Safe, idempotent)
    db = SessionLocal()
    try:
        if not getattr(app.state, "skip_admin_bootstrap", False):
            ensure_initial_admin(db, app_settings=settings)
        SettingsService(db).initialize_defaults()
    except AdminBootstrapError as exc:
        # `logger` is reassigned further down this function, which makes it a
        # local name here, so fetch the module logger directly.
        logging.getLogger(__name__).critical("Admin bootstrap failed: %s", exc)
        raise
    finally:
        db.close()
    # --------------------------------------

    # SETUP LOGGING
    # Each worker configures its own logger instance pointing to the same file.
    log_level = get_system_setting(setting_keys.GENERAL_LOG_LEVEL, "INFO")
    logger = log_config.setup_logging(log_level)

    worker_pid = os.getpid()
    logger.info(f"Worker process PID:{worker_pid} startup (Log Level: {log_level})")

    # --- 2. SINGLETON SETUP (Run ONLY on Main Process, cross plat.) ---
    # This protection is strictly for the Watcher and Scheduler.
    # We don't want 4 workers all trying to scan the library at once.

    lock_file_path = settings.cache_dir / "scheduler.lock"
    lock_file_path.parent.mkdir(parents=True, exist_ok=True)

    # We open the file, but we don't close it until shutdown
    lock_file = open(lock_file_path, "w")
    is_manager = False

    try:
        # Portalocker handles the OS differences automatically.
        # LOCK_EX = Exclusive, LOCK_NB = Non-Blocking
        portalocker.lock(lock_file, portalocker.LOCK_EX | portalocker.LOCK_NB)
        is_manager = True
    except portalocker.LockException:
        # Lock is held by another worker. Catch only this: anything else that
        # fails during startup must be logged as the error it is.
        logger.info(f"Worker {worker_pid} could not acquire lock. Skipping singletons.")

    if is_manager:
        logger.info(f"Worker {worker_pid} acquired Manager Lock. Starting Watcher, Scan Manager & Scheduler...")

        build_commit = get_build_commit_hash()
        logger.info(f"Parker v{settings.version} (commit: {build_commit[:7] if build_commit else 'unknown'})")

        try:
            with SessionLocal() as diagnostics_db:
                log_startup_diagnostics(
                    diagnostics_db,
                    database_url=settings.database_url,
                )
        except Exception as exc:
            logger.warning("Startup storage diagnostic failed: %s", exc)

        # Databases created before statistics refreshes were added have none until the next
        # scan, and SQLite can pick very slow plans without them.
        try:
            with SessionLocal() as stats_db:
                if refresh_query_planner_statistics(stats_db, only_if_missing=True):
                    logger.info("Created database statistics for the query planner")
        except Exception as exc:
            logger.warning("Database statistics refresh failed: %s", exc)

        # Start the watcher, scan queue workers and scheduler one at a time, so
        # one that fails to start doesn't keep the others from starting.
        for service_name, start_service in (
            ("Library watcher", library_watcher.start),
            ("Scan manager", scan_manager.start),
            ("Scheduler", scheduler_service.start),
        ):
            try:
                start_service()
            except Exception:
                logger.exception(f"{service_name} failed to start")

        # Announce What's New after an upgrade and run the daily notification
        # checks once, in case the server was off when they were due. The update
        # check contacts GitHub, so this runs in the background to keep startup
        # fast on servers without internet access.
        threading.Thread(target=_run_startup_notifications, name="startup-notifications", daemon=True).start()

    yield

    # --- SHUTDOWN ---
    logger.info(f"Worker {worker_pid} shutting down...")

    if is_manager:
        logger.info(f"Worker {worker_pid} is Manager, also stopping services...")
        for service_name, stop_service in (
            ("Library watcher", library_watcher.stop),
            ("Scan manager", scan_manager.stop),
            ("Scheduler", scheduler_service.stop),
        ):
            try:
                stop_service()
            except Exception:
                logger.exception(f"{service_name} failed to stop")

        # Release lock
        try:
            portalocker.unlock(lock_file)
            lock_file.close()
            # Optional: Remove file (safeish, but not strictly required)
            if lock_file_path.exists():
                os.remove(lock_file_path)
                logger.debug("Manager lock file deleted")
        except Exception as e:
            logger.error(f"Error releasing lock: {e}")


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    root_path=settings.clean_base_url,
)
app.state.settings = settings

# CORS middleware (adjust origins as needed)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,  # In production, specify your domains
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)

# Mount static files
app.mount("/static", StaticFiles(directory="static"), name="static")


PASSWORD_CHANGE_REQUIRED_DETAIL = "Password change required"
FORCE_PASSWORD_CHANGE_PATH = "/user/change-password"
PASSWORD_CHANGE_EXEMPT_PATHS = {
    "/api/auth/token",
    "/api/auth/refresh",
    "/api/auth/me",
    "/api/users/me/password",
    FORCE_PASSWORD_CHANGE_PATH,
    "/health",
}


def _normalized_request_path(request: Request) -> str:
    path = request.url.path or "/"
    base_url = settings.clean_base_url.rstrip("/")
    if base_url and path.startswith(f"{base_url}/"):
        return path[len(base_url):] or "/"
    return path


def _is_password_change_exempt_path(path: str) -> bool:
    return (
        path in PASSWORD_CHANGE_EXEMPT_PATHS
        or path.startswith("/static/")
        or path == "/favicon.ico"
    )


def _request_access_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization") or ""
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()
    return request.cookies.get("access_token")


def _user_must_change_password(username: str) -> bool:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        return bool(user and user.must_change_password)
    finally:
        db.close()


@app.middleware("http")
async def enforce_required_password_change(request: Request, call_next):
    path = _normalized_request_path(request)
    if request.method == "OPTIONS" or _is_password_change_exempt_path(path):
        return await call_next(request)

    token = _request_access_token(request)
    if not token:
        return await call_next(request)

    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
        username = payload.get("sub")
    except JWTError:
        return await call_next(request)

    if not username:
        return await call_next(request)

    if is_password_change_known_not_required(username):
        return await call_next(request)

    # Run the blocking query in the threadpool. Waiting for a pool connection
    # on the event loop would freeze every request in this worker.
    must_change_password = await run_in_threadpool(_user_must_change_password, username)

    if not must_change_password:
        remember_password_change_not_required(username)
        return await call_next(request)

    if path.startswith(("/api", "/opds")):
        return JSONResponse(
            status_code=403,
            content={"detail": PASSWORD_CHANGE_REQUIRED_DETAIL},
        )

    target_url = f"{settings.clean_base_url}{FORCE_PASSWORD_CHANGE_PATH}"
    if path != "/login":
        return_url = get_redirect_url(path, request.url.query)
        if return_url:
            target_url = f"{target_url}?next={return_url}"

    return RedirectResponse(url=target_url)



# Global exception handler
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):


    # --- Allow OPDS/API to handle their own Auth errors ---
    # If we are in the API or OPDS, do NOT redirect to the HTML login page.
    # We must return the raw JSON/Error so the Basic Auth header is sent to the client.
    if request.url.path.startswith(("/opds", "/api")):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers  # CRITICAL: This passes the 'WWW-Authenticate' header
        )


    # Standard Web UI Logic
    # If HTML request and 401, redirect to Login
    if exc.status_code == 401 and "text/html" in request.headers.get("accept", ""):

        return_url = get_redirect_url(request.url.path, request.url.query)

        # Use settings.clean_base_url to ensure the subpath is included
        login_path = f"{settings.clean_base_url}/login?next={return_url}"

        return RedirectResponse(url=login_path)

    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"status_code": exc.status_code, "detail": exc.detail},
            status_code=exc.status_code
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail}
    )

@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unexpected error: {exc}", exc_info=True)
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"status_code": 500, "detail": "Internal server error"},
            status_code=500
        )
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error"}
    )


# --- ROUTER REGISTRATION ---

# 1. API Routers (JSON)
app.include_router(home.router, prefix="/api/home", tags=["home"])
app.include_router(libraries.router, prefix="/api/libraries", tags=["libraries"])
app.include_router(series.router, prefix="/api/series", tags=["series"])
app.include_router(volumes.router, prefix="/api/volumes", tags=["volumes"])
app.include_router(comics.router, prefix="/api/comics", tags=["comics"])
app.include_router(people.router, prefix="/api/people", tags=["people"])
app.include_router(reader.router, prefix="/api/reader", tags=["reader"])
app.include_router(bookmarks.router, prefix="/api/bookmarks", tags=["bookmarks"])
app.include_router(reading_lists.router, prefix="/api/reading-lists", tags=["reading-lists"])
app.include_router(collections.router, prefix="/api/collections", tags=["collections"])
app.include_router(progress.router, prefix="/api/progress", tags=["progress"])
app.include_router(batch.router, prefix="/api/batch", tags=["batch"])
app.include_router(search.router, prefix="/api/search", tags=["search"])
app.include_router(insights.router, prefix="/api/insights", tags=["insights"])
app.include_router(timelines.router, prefix="/api/timelines", tags=["timelines"])
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(settings_api.router, prefix="/api/settings", tags=["settings"])
app.include_router(saved_searches.router, prefix="/api/saved-searches", tags=["saved-searches"])
app.include_router(smart_lists.router, prefix="/api/smart-lists", tags=["smart-lists"])
app.include_router(pull_lists.router, prefix="/api/pull-lists", tags=["pull-lists"])
app.include_router(cover_murals.router, prefix="/api/cover-murals", tags=["cover-murals"])
app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
app.include_router(notifications.router, prefix="/api/notifications", tags=["notifications"])
app.include_router(notifications.whats_new_router, prefix="/api/whats-new", tags=["whats-new"])
app.include_router(problem_reports.router, prefix="/api/problems", tags=["problems"])
app.include_router(problem_reports.admin_router, prefix="/api/problems", tags=["problems", "admin"])
app.include_router(promoted_rails.router, prefix="/api/promoted-rails", tags=["promoted-rails", "admin"])

# Pure admin routers
app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks", "admin"])
app.include_router(stats.router, prefix="/api/stats", tags=["stats", "admin"])
app.include_router(reports.router, prefix="/api/reports", tags=["reports", "admin"])
app.include_router(migration.router, prefix="/api/migration", tags=["migration", "admin"])
app.include_router(cbl_sources.router, prefix="/api/cbl-sources", tags=["cbl-sources", "admin"])
app.include_router(cbl_catalog.router, prefix="/api/cbl-catalog", tags=["cbl-catalog", "admin"])




# 2. Frontend Routers (HTML)
# We don't use a prefix for 'pages' because they live at the root (/)
app.include_router(pages.router, tags=["pages"])

# 3. Admin Routers (HTML)
# We add the /admin prefix here so we don't have to type it in every route in admin.py
app.include_router(admin.router, prefix="/admin", tags=["admin"])

# OPDS Routers
app.include_router(opds.router)

# Health check endpoint
@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "service": "parker"}



