import threading
import time
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, call

import pytest
from watchdog.observers import Observer

import app.services.watcher as watcher
from app.services.settings_service import SCANNING_BATCH_WINDOW_MIN_SECONDS


class DummyTimer:
    def __init__(self, interval, callback):
        self.interval = interval
        self.callback = callback
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


def _watcher_instance():
    inst = object.__new__(watcher.LibraryWatcher)
    inst.logger = MagicMock()
    inst.observer = MagicMock()
    inst.watches = {}
    # Running, as in the worker that holds the manager lock; refresh_watches
    # does nothing elsewhere.
    inst.is_running = True
    inst._stop_event = threading.Event()
    inst._resync_thread = None
    inst._reported_problems = set()
    inst._initialized = True
    return inst


def test_library_event_handler_stop_cancels_pending_timer():
    handler = watcher.LibraryEventHandler(11, batch_window_seconds=10)
    timer = MagicMock()
    handler._timer = timer

    handler.stop()

    assert handler._stopped is True
    timer.cancel.assert_called_once()
    assert handler._timer is None


def test_library_event_handler_trigger_scan_stopped_skips_queue(monkeypatch):
    handler = watcher.LibraryEventHandler(11, batch_window_seconds=10)
    handler._stopped = True

    add_task = MagicMock()
    monkeypatch.setattr(watcher.scan_manager, "add_task", add_task)

    handler._trigger_scan()

    add_task.assert_not_called()


def test_library_event_handler_trigger_scan_active_queues(monkeypatch):
    handler = watcher.LibraryEventHandler(22, batch_window_seconds=10)
    handler._timer = object()

    add_task = MagicMock()
    monkeypatch.setattr(watcher.scan_manager, "add_task", add_task)

    handler._trigger_scan()

    assert handler._timer is None
    add_task.assert_called_once_with(22, force=False)


def test_library_event_handler_trigger_scan_logs_coalesced_count(monkeypatch):
    handler = watcher.LibraryEventHandler(23, batch_window_seconds=10)
    handler._timer = object()
    handler._coalesced_event_count = 4
    handler.logger = MagicMock()

    add_task = MagicMock()
    monkeypatch.setattr(watcher.scan_manager, "add_task", add_task)

    handler._trigger_scan()

    assert handler._timer is None
    assert handler._coalesced_event_count == 0
    handler.logger.info.assert_called_once()
    assert "coalescing 4 additional event(s)" in handler.logger.info.call_args.args[0]
    add_task.assert_called_once_with(23, force=False)


def test_library_event_handler_on_any_event_filters_and_batches(monkeypatch):
    timer_ctor = MagicMock(side_effect=lambda interval, callback: DummyTimer(interval, callback))
    monkeypatch.setattr(watcher.threading, "Timer", timer_ctor)

    handler = watcher.LibraryEventHandler(33, batch_window_seconds=30)

    directory_event = SimpleNamespace(is_directory=True, src_path="/lib/folder", event_type="modified")
    ignored_ext = SimpleNamespace(is_directory=False, src_path="/lib/issue.tmp", event_type="created")
    ignored_name = SimpleNamespace(is_directory=False, src_path="/lib/thumbs.db", event_type="modified")
    ignored_dir = SimpleNamespace(is_directory=False, src_path="/lib/storage/issue.cbz", event_type="moved")
    opened_event = SimpleNamespace(is_directory=False, src_path="/lib/comics/issue.cbz", event_type="opened")
    closed_no_write_event = SimpleNamespace(is_directory=False, src_path="/lib/comics/issue.cbz", event_type="closed_no_write")
    good_event = SimpleNamespace(is_directory=False, src_path="/lib/comics/issue.cbz", event_type="modified")

    handler.on_any_event(directory_event)
    handler.on_any_event(ignored_ext)
    handler.on_any_event(ignored_name)
    handler.on_any_event(ignored_dir)
    handler.on_any_event(opened_event)
    handler.on_any_event(closed_no_write_event)
    handler.on_any_event(good_event)
    handler.on_any_event(good_event)

    timer_ctor.assert_called_once()
    created_timer = handler._timer
    assert isinstance(created_timer, DummyTimer)
    assert created_timer.interval == 30
    assert created_timer.started is True


def test_library_event_handler_uses_moved_destination_for_temp_rewrite(monkeypatch):
    timer_ctor = MagicMock(side_effect=lambda interval, callback: DummyTimer(interval, callback))
    monkeypatch.setattr(watcher.threading, "Timer", timer_ctor)

    handler = watcher.LibraryEventHandler(35, batch_window_seconds=30)
    handler.logger = MagicMock()
    event = SimpleNamespace(
        is_directory=False,
        src_path="/lib/comics/issue.cbz.tmp",
        dest_path="/lib/comics/issue.cbz",
        event_type="moved",
    )

    handler.on_any_event(event)

    timer_ctor.assert_called_once()
    handler.logger.debug.assert_called_once()
    assert "issue.cbz" in handler.logger.debug.call_args.args[0]


def test_library_event_handler_logs_actionable_event_during_existing_batch(monkeypatch):
    timer_ctor = MagicMock(side_effect=lambda interval, callback: DummyTimer(interval, callback))
    monkeypatch.setattr(watcher.threading, "Timer", timer_ctor)

    handler = watcher.LibraryEventHandler(36, batch_window_seconds=30)
    handler.logger = MagicMock()
    event = SimpleNamespace(is_directory=False, src_path="/lib/comics/issue.cbz", event_type="modified")

    handler.on_any_event(event)
    handler.on_any_event(event)
    handler.on_any_event(event)

    timer_ctor.assert_called_once()
    assert handler.logger.debug.call_count == 2
    assert handler._coalesced_event_count == 2
    assert "Existing batch window will rescan" in handler.logger.debug.call_args.args[0]


@pytest.mark.parametrize("event_type", ["created", "modified", "moved", "deleted", "closed"])
def test_library_event_handler_starts_timer_for_actionable_event_types(monkeypatch, event_type):
    timer_ctor = MagicMock(side_effect=lambda interval, callback: DummyTimer(interval, callback))
    monkeypatch.setattr(watcher.threading, "Timer", timer_ctor)

    handler = watcher.LibraryEventHandler(34, batch_window_seconds=45)
    event = SimpleNamespace(is_directory=False, src_path="/lib/comics/issue.cbz", event_type=event_type)

    handler.on_any_event(event)

    timer_ctor.assert_called_once()
    assert handler._timer.interval == 45
    assert handler._timer.started is True


def test_library_event_handler_on_any_event_stopped_does_not_start_timer(monkeypatch):
    timer_ctor = MagicMock()
    monkeypatch.setattr(watcher.threading, "Timer", timer_ctor)

    handler = watcher.LibraryEventHandler(44, batch_window_seconds=20)
    handler._stopped = True

    event = SimpleNamespace(is_directory=False, src_path="/lib/comics/new.cbz", event_type="created")
    handler.on_any_event(event)

    timer_ctor.assert_not_called()


def test_library_watcher_singleton_new_and_init_guard(monkeypatch):
    monkeypatch.setattr(watcher.LibraryWatcher, "_instance", None)

    fake_observer = MagicMock()
    observer_ctor = MagicMock(return_value=fake_observer)
    monkeypatch.setattr(watcher, "Observer", observer_ctor)

    first = watcher.LibraryWatcher()
    second = watcher.LibraryWatcher()

    assert first is second
    assert first.observer is fake_observer
    observer_ctor.assert_called_once()

    keep = object()
    first.observer = keep
    watcher.LibraryWatcher.__init__(first)
    assert first.observer is keep


def test_library_watcher_start_and_stop_only_once():
    inst = _watcher_instance()
    inst.is_running = False
    inst._sync_watches = MagicMock()

    inst.start()
    inst.start()

    inst._sync_watches.assert_called_once()
    inst.observer.start.assert_called_once()
    assert inst.is_running is True

    inst.stop()
    inst.stop()

    inst.observer.stop.assert_called_once()
    inst.observer.join.assert_called_once()
    assert inst.is_running is False


def test_refresh_watches_adds_and_removes_and_closes_session(monkeypatch):
    inst = _watcher_instance()

    old_watch = object()
    old_handler = MagicMock()
    inst.watches = {(1, 10): (old_watch, old_handler)}

    lib = SimpleNamespace(id=2, active_roots=[SimpleNamespace(id=20, path="/library/two")])

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [lib]
    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)

    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: "75")

    new_handler = MagicMock()
    handler_ctor = MagicMock(return_value=new_handler)
    monkeypatch.setattr(watcher, "LibraryEventHandler", handler_ctor)

    inst.observer.schedule.return_value = "new-watch"

    inst.refresh_watches()

    handler_ctor.assert_called_once_with(2, 75)
    inst.observer.schedule.assert_called_once_with(new_handler, "/library/two", recursive=True)
    old_handler.stop.assert_called_once()
    inst.observer.unschedule.assert_called_once_with(old_watch)
    assert (1, 10) not in inst.watches
    assert (2, 20) in inst.watches
    db.close.assert_called_once()


def test_refresh_watches_clamps_batch_window_to_minimum(monkeypatch):
    inst = _watcher_instance()

    lib = SimpleNamespace(id=14, active_roots=[SimpleNamespace(id=140, path="/library/minimum")])

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [lib]
    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)

    monkeypatch.setattr(
        watcher,
        "get_cached_setting",
        lambda key, default: str(SCANNING_BATCH_WINDOW_MIN_SECONDS - 1),
    )

    new_handler = MagicMock()
    handler_ctor = MagicMock(return_value=new_handler)
    monkeypatch.setattr(watcher, "LibraryEventHandler", handler_ctor)

    inst.observer.schedule.return_value = "new-watch"

    inst.refresh_watches()

    handler_ctor.assert_called_once_with(14, SCANNING_BATCH_WINDOW_MIN_SECONDS)
    inst.observer.schedule.assert_called_once_with(
        new_handler,
        "/library/minimum",
        recursive=True,
    )
    db.close.assert_called_once()


def test_refresh_watches_schedules_all_active_roots_for_library(monkeypatch):
    inst = _watcher_instance()

    lib = SimpleNamespace(
        id=21,
        active_roots=[
            SimpleNamespace(id=210, path="/library/root-a"),
            SimpleNamespace(id=211, path="/library/root-b"),
        ],
    )

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [lib]
    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)
    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: 60)

    handlers = [MagicMock(), MagicMock()]
    handler_ctor = MagicMock(side_effect=handlers)
    monkeypatch.setattr(watcher, "LibraryEventHandler", handler_ctor)
    inst.observer.schedule.side_effect = ["watch-a", "watch-b"]

    inst.refresh_watches()

    assert handler_ctor.call_args_list == [call(21, 60), call(21, 60)]
    assert inst.observer.schedule.call_args_list == [
        call(handlers[0], "/library/root-a", recursive=True),
        call(handlers[1], "/library/root-b", recursive=True),
    ]
    assert set(inst.watches.keys()) == {(21, 210), (21, 211)}
    db.close.assert_called_once()


def test_refresh_watches_keeps_existing_watch_without_reschedule(monkeypatch):
    inst = _watcher_instance()
    keep_watch = object()
    keep_handler = MagicMock()
    inst.watches = {(9, 90): (keep_watch, keep_handler)}

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [SimpleNamespace(id=9, active_roots=[SimpleNamespace(id=90, path="/library/nine")])]

    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)
    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: 600)

    inst.refresh_watches()

    inst.observer.schedule.assert_not_called()
    inst.observer.unschedule.assert_not_called()
    keep_handler.stop.assert_not_called()
    assert (9, 90) in inst.watches


def test_refresh_watches_logs_schedule_errors(monkeypatch):
    inst = _watcher_instance()

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [SimpleNamespace(id=12, active_roots=[SimpleNamespace(id=120, path="/library/bad")])]

    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)
    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: 10)
    monkeypatch.setattr(watcher, "LibraryEventHandler", MagicMock(return_value=MagicMock()))
    inst.observer.schedule.side_effect = RuntimeError("schedule failed")

    inst.refresh_watches()

    assert 12 not in inst.watches
    inst.logger.error.assert_called()
    db.close.assert_called_once()


def test_refresh_watches_closes_session_when_query_raises(monkeypatch):
    inst = _watcher_instance()

    db = MagicMock()
    db.query.side_effect = RuntimeError("db broke")
    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)

    with pytest.raises(RuntimeError, match="db broke"):
        inst.refresh_watches()

    db.close.assert_called_once()


def test_concurrent_refresh_watches_schedules_root_once(monkeypatch):
    inst = _watcher_instance()

    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = [SimpleNamespace(id=5, active_roots=[SimpleNamespace(id=50, path="/library/five")])]

    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)
    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: 60)
    monkeypatch.setattr(watcher, "LibraryEventHandler", MagicMock(return_value=MagicMock()))

    def slow_schedule(handler, path, recursive):
        # Give the other thread time to reach its own check for this root.
        time.sleep(0.1)
        return "watch"

    inst.observer.schedule.side_effect = slow_schedule

    threads = [threading.Thread(target=inst.refresh_watches) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    inst.observer.schedule.assert_called_once()
    assert list(inst.watches.keys()) == [(5, 50)]


def test_real_watchdog_event_queues_scan_for_new_archive(monkeypatch, tmp_path):
    add_task = MagicMock()
    monkeypatch.setattr(watcher.scan_manager, "add_task", add_task)

    observer = Observer()
    handler = watcher.LibraryEventHandler(77, batch_window_seconds=0.1)
    watch = observer.schedule(handler, str(tmp_path), recursive=True)

    observer.start()
    try:
        archive_path = tmp_path / "new-issue.cbz"
        archive_path.write_bytes(b"not a real archive for watcher coverage")

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if add_task.called:
                break
            time.sleep(0.05)

        add_task.assert_called_once_with(77, force=False)
    finally:
        handler.stop()
        observer.unschedule(watch)
        observer.stop()
        observer.join(timeout=5)


def _mock_watched_libraries(monkeypatch, libraries):
    db = MagicMock()
    q = db.query.return_value
    q.options.return_value = q
    q.filter.return_value = q
    q.all.return_value = libraries
    monkeypatch.setattr(watcher, "SessionLocal", lambda: db)
    monkeypatch.setattr(watcher, "get_cached_setting", lambda key, default: 60)
    return q


def _wait_for(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_refresh_watches_does_nothing_in_a_worker_not_running_the_watcher(monkeypatch):
    # Only the worker holding the manager lock runs the watcher. Elsewhere a
    # refresh would schedule watches on an observer that never starts.
    inst = _watcher_instance()
    inst.is_running = False
    session_ctor = MagicMock()
    monkeypatch.setattr(watcher, "SessionLocal", session_ctor)

    inst.refresh_watches()

    session_ctor.assert_not_called()
    inst.observer.schedule.assert_not_called()


def test_running_watcher_picks_up_edits_saved_by_other_workers(monkeypatch):
    inst = _watcher_instance()
    inst.is_running = False
    q = _mock_watched_libraries(monkeypatch, [])
    monkeypatch.setattr(watcher.LibraryWatcher, "RESYNC_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(watcher, "LibraryEventHandler", MagicMock(return_value=MagicMock()))

    inst.start()
    resync_thread = inst._resync_thread
    try:
        inst.observer.schedule.assert_not_called()

        # Another worker turns on watch mode. Its refresh_watches call can't
        # reach this process, so only the resync can pick it up.
        q.all.return_value = [SimpleNamespace(id=3, name="Three", active_roots=[SimpleNamespace(id=30, path="/library/three")])]

        assert _wait_for(lambda: inst.observer.schedule.called)
        inst.observer.schedule.assert_called_once_with(ANY, "/library/three", recursive=True)
    finally:
        inst.stop()

    assert not resync_thread.is_alive()


def test_resync_loop_keeps_running_after_a_failed_sync(monkeypatch):
    inst = _watcher_instance()
    monkeypatch.setattr(watcher.LibraryWatcher, "RESYNC_INTERVAL_SECONDS", 0.01)
    inst._sync_watches = MagicMock(side_effect=[RuntimeError("db broke"), None, None, None, None, None])

    thread = threading.Thread(target=inst._resync_loop)
    thread.start()
    try:
        assert _wait_for(lambda: inst._sync_watches.call_count >= 2)
    finally:
        inst._stop_event.set()
        thread.join(timeout=5)

    inst.logger.exception.assert_called_once()


def test_failed_watch_is_logged_once_and_retried_without_piling_up_handlers(monkeypatch):
    # A root on an offline share fails every resync until it comes back.
    inst = _watcher_instance()
    _mock_watched_libraries(monkeypatch, [SimpleNamespace(id=4, name="Four", active_roots=[SimpleNamespace(id=40, path="/library/offline")])])
    monkeypatch.setattr(watcher, "LibraryEventHandler", MagicMock(side_effect=lambda *args: MagicMock()))
    inst.observer.schedule.side_effect = [FileNotFoundError("offline"), FileNotFoundError("offline"), "watch"]

    inst.refresh_watches()
    inst.refresh_watches()

    assert inst.watches == {}
    assert inst.logger.error.call_count == 1
    # watchdog keeps a handler registered when scheduling fails, so each
    # failed attempt must remove its own.
    assert inst.observer.remove_handler_for_watch.call_count == 2

    inst.refresh_watches()

    assert list(inst.watches.keys()) == [(4, 40)]
    assert inst.logger.error.call_count == 1


def test_watcher_starts_with_a_missing_root_and_watches_it_once_it_appears(monkeypatch, tmp_path):
    # An offline share at startup used to make observer.start() raise, so the
    # watcher never started, and main.py then skipped the job queue and scheduler.
    add_task = MagicMock()
    monkeypatch.setattr(watcher.scan_manager, "add_task", add_task)
    monkeypatch.setattr(watcher.LibraryWatcher, "RESYNC_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(watcher, "_get_batch_window_seconds", lambda: 0.1)
    root = tmp_path / "offline-share"
    _mock_watched_libraries(monkeypatch, [SimpleNamespace(id=6, name="Six", active_roots=[SimpleNamespace(id=60, path=str(root))])])

    inst = _watcher_instance()
    inst.is_running = False
    inst.observer = Observer()

    inst.start()
    try:
        assert inst.is_running is True
        assert inst.watches == {}
        inst.logger.error.assert_called_once()

        root.mkdir()
        assert _wait_for(lambda: (6, 60) in inst.watches)

        (root / "new-issue.cbz").write_bytes(b"not a real archive for watcher coverage")
        assert _wait_for(lambda: add_task.called)
        add_task.assert_called_once_with(6, force=False)
    finally:
        inst.stop()
