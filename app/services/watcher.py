import time
import logging
import threading
from pathlib import Path
from sqlalchemy.orm import selectinload
from watchdog.observers import Observer
from watchdog.observers.api import ObservedWatch
from watchdog.events import FileSystemEventHandler
from app.core import setting_keys
from app.database import SessionLocal
from app.models.library import Library
from app.services.scan_manager import scan_manager
from app.services.settings_service import SettingsService

from app.core.settings_loader import get_cached_setting


class LibraryEventHandler(FileSystemEventHandler):
    """
        Handles file system events for a specific library.
        Uses a 'Batching Window' strategy: The first event starts a timer.
        Subsequent events are coalesced until the timer fires.
    """

    def __init__(self, library_id: int, batch_window_seconds: int = 600): # Default 10 mins
        self.library_id = library_id
        self.batch_window_seconds = batch_window_seconds
        self._timer = None
        self._lock = threading.Lock()
        self._stopped = False
        self._coalesced_event_count = 0

        self.logger = logging.getLogger(__name__)

        # Watchdog can emit read-only events such as "opened" when a comic is
        # read by Parker or another app. Only events that imply content or path
        # changes should start a scan batch.
        self.actionable_event_types = {'created', 'modified', 'moved', 'deleted', 'closed'}

        # Files to completely ignore
        self.ignored_extensions = {'.webp', '.part', '.tmp', '.crdownload'}
        self.ignored_names = {'.ds_store', 'thumbs.db', 'desktop.ini'}
        # Directories to ignore
        self.ignored_dirs = {'storage', '.git', '__pycache__'}


    def stop(self):
        """Cancel any pending scan timers (used when disabling watch mode)"""
        with self._lock:
            self._stopped = True
            if self._timer:
                self._timer.cancel()
                self._timer = None
                self._coalesced_event_count = 0

    def _trigger_scan(self):
        """Trigger the scan and reset the timer"""
        with self._lock:
            # If we were stopped while waiting, don't scan
            if self._stopped:
                return
            self._timer = None
            coalesced_event_count = self._coalesced_event_count
            self._coalesced_event_count = 0

        if coalesced_event_count:
            self.logger.info(
                f"Watcher: Batch window ended for Library {self.library_id} "
                f"after coalescing {coalesced_event_count} additional event(s). "
                "Queuing scan..."
            )
        else:
            self.logger.info(f"Watcher: Batch window ended for Library {self.library_id}. Queuing scan...")
        scan_manager.add_task(self.library_id, force=False)

    def _is_ignored_path(self, path: Path) -> bool:
        """Return True when a path is watcher noise."""
        # Ignore thumbnails and temp files
        if path.suffix.lower() in self.ignored_extensions:
            return True

        # Ignore system files
        if path.name.lower() in self.ignored_names:
            return True

        # Ignore internal storage/git folders if they somehow got into the watch path
        # Check if any part of the path matches ignored dirs
        if any(part in self.ignored_dirs for part in path.parts):
            return True

        return False

    def _actionable_path_for_event(self, event) -> Path | None:
        """Pick the path that should represent this filesystem event."""
        paths = [Path(event.src_path)]

        # Metadata tools often rewrite archives by creating a temp file and
        # renaming it over the comic. For those moved events, src_path can be
        # ignored noise while dest_path is the actual archive that changed.
        dest_path = getattr(event, "dest_path", None)
        if event.event_type == "moved" and dest_path:
            paths.insert(0, Path(dest_path))

        for path in paths:
            if not self._is_ignored_path(path):
                return path

        return None

    def on_any_event(self, event):
        """Called on filesystem events and queues scans for actionable changes."""
        if event.is_directory:
            return

        if event.event_type not in self.actionable_event_types:
            return

        path = self._actionable_path_for_event(event)
        if not path:
            return

        # Coalescing Logic (Batching)
        # If a timer is already running, log that this change is covered by it.
        # If no timer, start one.
        with self._lock:
            if self._stopped:
                return

            if self._timer:
                self._coalesced_event_count += 1
                if self._coalesced_event_count == 1:
                    self.logger.debug(
                        f"Watcher: Change detected in Library {self.library_id} "
                        f"({event.event_type}: {path.name}). Existing batch window will rescan."
                    )
                return

            self.logger.debug(
                f"Watcher: Change detected in Library {self.library_id} "
                f"({event.event_type}: {path.name}). "
                f"Starting {self.batch_window_seconds}s batch window."
            )

            # Start timer
            self._coalesced_event_count = 0
            self._timer = threading.Timer(self.batch_window_seconds, self._trigger_scan)
            self._timer.start()


class LibraryWatcher:
    _instance = None
    # Library routes can call refresh_watches from several threads at once.
    _refresh_lock = threading.Lock()
    # Only the worker holding the manager lock runs the watcher, but a library
    # edit can land on any worker. The running watcher re-reads the database
    # this often so it picks up edits saved by the other workers.
    RESYNC_INTERVAL_SECONDS = 60

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(LibraryWatcher, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self.logger = logging.getLogger(__name__)
        self.observer = Observer()
        self.watches = {}  # Map (library_id, root_id) -> (watch_object, handler)
        self.is_running = False
        self._stop_event = threading.Event()
        self._resync_thread: threading.Thread | None = None
        # Problems already logged, so the periodic resync logs each one once.
        self._reported_problems: set[tuple] = set()
        self._initialized = True

    def start(self):
        """Start the background observer thread"""
        if not self.is_running:
            # Start the observer before adding watches: a watch added to a
            # stopped observer only fails when the observer starts, so one
            # missing root would stop the whole watcher from starting (and
            # main.py would then skip the job queue and scheduler). Added to
            # a running observer, it fails alone and is retried.
            self.observer.start()
            self.is_running = True
            self._sync_watches()
            self._stop_event.clear()
            self._resync_thread = threading.Thread(
                target=self._resync_loop,
                name="library-watcher-resync",
                daemon=True,
            )
            self._resync_thread.start()
            self.logger.info("Library Watcher Started")

    def stop(self):
        """Stop the observer"""
        if self.is_running:
            self._stop_event.set()
            if self._resync_thread is not None:
                self._resync_thread.join(timeout=5)
                self._resync_thread = None
            self.observer.stop()
            self.observer.join()
            self.is_running = False
            self.logger.info("Library Watcher Stopped")

    def refresh_watches(self):
        """Sync active watches with the Database.

        Does nothing in a worker that isn't running the watcher: the running
        watcher picks up the change on its next resync.
        """
        if not self.is_running:
            return
        self._sync_watches()

    def _sync_watches(self):
        with self._refresh_lock:
            self._refresh_watches()

    def _resync_loop(self):
        while not self._stop_event.wait(self.RESYNC_INTERVAL_SECONDS):
            try:
                self._sync_watches()
            except Exception:
                self.logger.exception("Library watcher resync failed")

    def _report_once(self, problems: set[tuple], problem: tuple, message: str):
        problems.add(problem)
        if problem not in self._reported_problems:
            self.logger.error(message)

    def _refresh_watches(self):
        db = SessionLocal()
        try:
            # 1. Get all libraries that should be watched
            libraries = (
                db.query(Library)
                .options(selectinload(Library.roots))
                .filter(Library.watch_mode == True)
                .all()
            )
            active_roots = {
                (lib.id, root.id): (lib, root)
                for lib in libraries
                for root in lib.active_roots
            }
            active_keys = set(active_roots.keys())
            current_keys = set(self.watches.keys())

            # Fetch Dynamic Setting (Default 600s if missing)
            # We fetch it once per refresh so all new watches use the updated value.
            # (Existing watches won't update their timeout until they are restarted, which is fine)
            batch_window = _get_batch_window_seconds()

            # 2. Add new watches
            problems: set[tuple] = set()
            for lib in libraries:
                if not lib.active_roots:
                    self._report_once(
                        problems,
                        ("no_active_roots", lib.id),
                        f"Library {lib.id} ('{lib.name}') has no active roots; skipping watch",
                    )

            for key, (lib, active_root) in active_roots.items():
                if key in self.watches:
                    continue

                handler = LibraryEventHandler(lib.id, int(batch_window))
                try:
                    watch = self.observer.schedule(handler, active_root.path, recursive=True)
                except Exception as e:
                    # A failed schedule leaves the handler registered in watchdog.
                    # Remove it so retries on later resyncs don't pile them up.
                    try:
                        self.observer.remove_handler_for_watch(
                            handler, ObservedWatch(active_root.path, recursive=True)
                        )
                    except KeyError:
                        pass
                    self._report_once(
                        problems,
                        ("watch_failed", key),
                        f"Failed to watch {active_root.path}: {e}. Retrying every {self.RESYNC_INTERVAL_SECONDS}s.",
                    )
                    continue

                self.logger.info(f"Starting watch for: {active_root.path}")
                # Store both so we can cancel the handler later
                self.watches[key] = (watch, handler)

            self._reported_problems = problems

            # 3. Remove old watches (if disabled in DB)
            for key in current_keys:
                if key not in active_keys:
                    lib_id, root_id = key
                    self.logger.info(f"Stopping watch for Library {lib_id} root {root_id}")
                    watch, handler = self.watches[key]

                    # Cancel any pending timer
                    handler.stop()

                    # Unschedule from watchdog
                    self.observer.unschedule(watch)
                    del self.watches[key]

        finally:
            db.close()


# Global Instance
library_watcher = LibraryWatcher()


def _get_batch_window_seconds() -> int:
    raw_value = get_cached_setting(setting_keys.SCANNING_BATCH_WINDOW, 600)
    try:
        seconds = int(raw_value)
    except (TypeError, ValueError):
        return 600

    min_value = SettingsService.min_value_for(setting_keys.SCANNING_BATCH_WINDOW) or 0
    return max(seconds, min_value)
