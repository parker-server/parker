import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from apscheduler.schedulers.background import BackgroundScheduler

import app.services.scheduler as scheduler
from app.models.setting import SystemSetting


def _service():
    svc = object.__new__(scheduler.SchedulerService)
    svc._scheduler = MagicMock()
    return svc


def _session_local_factory(db):
    bind = db.get_bind()

    def _factory():
        return db.__class__(bind=bind)

    return _factory


def test_scheduler_singleton_new_initializes_once(monkeypatch):
    monkeypatch.setattr(scheduler.SchedulerService, "_instance", None)
    monkeypatch.setattr(scheduler.SchedulerService, "_scheduler", None)

    sched_obj = MagicMock()
    bg_ctor = MagicMock(return_value=sched_obj)
    monkeypatch.setattr(scheduler, "BackgroundScheduler", bg_ctor)

    first = scheduler.SchedulerService()
    second = scheduler.SchedulerService()

    assert first is second
    assert scheduler.SchedulerService._scheduler is sched_obj
    bg_ctor.assert_called_once()


def test_start_only_runs_when_not_running():
    svc = _service()
    svc._scheduler.running = False
    svc._scheduler.start.side_effect = lambda: setattr(svc._scheduler, "running", True)
    svc.reschedule_jobs = MagicMock()

    svc.start()
    svc.start()

    svc._scheduler.start.assert_called_once()
    svc.reschedule_jobs.assert_called_once()


def test_stop_only_runs_when_running():
    svc = _service()
    svc._scheduler.running = True

    svc.stop()
    svc._scheduler.running = False
    svc.stop()

    svc._scheduler.shutdown.assert_called_once()


def test_get_setting_value_reads_existing_and_falls_back(monkeypatch, db):
    svc = _service()
    monkeypatch.setattr(scheduler, "SessionLocal", _session_local_factory(db))

    db.add(
        SystemSetting(
            key="system.task.scan.interval",
            value="daily",
            category="system",
            data_type="string",
            label="Scan",
        )
    )
    db.commit()

    assert svc._get_setting_value("system.task.scan.interval", "weekly") == "daily"
    assert svc._get_setting_value("system.task.cleanup.interval", "monthly") == "monthly"


def test_get_setting_value_always_closes_session(monkeypatch):
    svc = _service()
    fake_db = MagicMock()
    q = fake_db.query.return_value
    q.filter.return_value = q
    q.first.return_value = None
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: fake_db)

    assert svc._get_setting_value("missing", "default") == "default"
    fake_db.close.assert_called_once()


def test_reschedule_jobs_removes_existing_and_skips_disabled(monkeypatch):
    svc = _service()
    svc._scheduler = MagicMock()

    monkeypatch.setattr(
        scheduler.SchedulerService,
        "_TASK_REGISTRY",
        {
            "scan": {
                "func": "run_scan_job",
                "default_interval": "daily",
                "default_hour": 4,
                "description": "Library Scan",
            },
            "cleanup": {
                "func": "run_cleanup_job",
                "default_interval": "monthly",
                "default_hour": 3,
                "description": "Cleanup",
            },
        },
    )

    lookup = {
        "system.task.scan.interval": "daily",
        "system.task.cleanup.interval": "disabled",
    }
    svc._get_setting_value = MagicMock(side_effect=lambda key, default: lookup[key])
    svc._get_trigger_for_interval = MagicMock(side_effect=lambda interval, hour: f"{interval}-{hour}")

    svc.reschedule_jobs()

    svc._scheduler.remove_all_jobs.assert_called_once()
    calls = {call.kwargs["id"]: call.kwargs for call in svc._scheduler.add_job.call_args_list}
    assert set(calls) == {"scan", "notification_checks", "interval_sync"}
    assert calls["scan"]["trigger"] == "daily-4"
    assert calls["scan"]["replace_existing"] is True


def test_reschedule_jobs_always_adds_daily_notification_checks(monkeypatch):
    svc = _service()
    svc._scheduler = MagicMock()
    monkeypatch.setattr(scheduler.SchedulerService, "_TASK_REGISTRY", {})

    svc.reschedule_jobs()

    calls = {call.kwargs["id"]: call.kwargs for call in svc._scheduler.add_job.call_args_list}
    kwargs = calls["notification_checks"]
    assert kwargs["replace_existing"] is True
    assert str(kwargs["trigger"].fields[5]) == str(svc.NOTIFICATION_CHECKS_HOUR)


def test_run_notification_checks_job_logs_failures(monkeypatch):
    calls = []

    class Session:
        def __enter__(self):
            return "session"

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(scheduler, "SessionLocal", Session)
    monkeypatch.setattr(scheduler, "run_notification_checks", lambda db: calls.append(db))
    scheduler.SchedulerService.run_notification_checks_job()
    assert calls == ["session"]

    def fail(db):
        raise RuntimeError("boom")

    monkeypatch.setattr(scheduler, "run_notification_checks", fail)
    scheduler.SchedulerService.run_notification_checks_job()  # does not raise


def test_get_trigger_for_interval_covers_all_mappings():
    daily = scheduler.SchedulerService._get_trigger_for_interval("daily", 1)
    weekly = scheduler.SchedulerService._get_trigger_for_interval("weekly", 2)
    monthly = scheduler.SchedulerService._get_trigger_for_interval("monthly", 3)
    fallback = scheduler.SchedulerService._get_trigger_for_interval("nonsense", 4)

    assert "hour='1'" in str(daily)
    assert "day_of_week='mon'" in str(weekly)
    assert "day='1'" in str(monthly)
    assert "day_of_week='mon'" in str(fallback)


def test_run_backup_job_success_and_failure(monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(scheduler, "logger", logger)

    monkeypatch.setattr(
        scheduler.BackupService,
        "create_backup",
        MagicMock(return_value={"filename": "backup.zip"}),
    )
    scheduler.SchedulerService.run_backup_job()
    logger.info.assert_any_call("Backup Complete: backup.zip")

    monkeypatch.setattr(
        scheduler.BackupService,
        "create_backup",
        MagicMock(side_effect=RuntimeError("backup broke")),
    )
    scheduler.SchedulerService.run_backup_job()
    logger.error.assert_called_with("Backup Failed: backup broke")


def test_run_cleanup_job_queued_skipped_and_exception(monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(scheduler, "logger", logger)

    add_cleanup = MagicMock(
        side_effect=[
            {"status": "queued", "job_id": 5},
            {"status": "ignored", "message": "already running"},
            RuntimeError("queue failed"),
        ]
    )
    monkeypatch.setattr(scheduler.scan_manager, "add_cleanup_task", add_cleanup)

    scheduler.SchedulerService.run_cleanup_job()
    scheduler.SchedulerService.run_cleanup_job()
    scheduler.SchedulerService.run_cleanup_job()

    logger.info.assert_any_call("Cleanup Job Queued: ID 5")
    logger.info.assert_any_call("Cleanup Skipped: already running")
    logger.error.assert_called_with("Failed to queue cleanup: queue failed")


def test_run_scan_job_handles_empty_success_and_error(monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(scheduler, "logger", logger)
    add_task = MagicMock()
    monkeypatch.setattr(scheduler.scan_manager, "add_task", add_task)

    db_empty = MagicMock()
    q_empty = db_empty.query.return_value
    q_empty.all.return_value = []

    libraries = [SimpleNamespace(id=1, name="A"), SimpleNamespace(id=2, name="B")]
    db_with_libs = MagicMock()
    q_libs = db_with_libs.query.return_value
    q_libs.all.return_value = libraries

    db_error = MagicMock()
    db_error.query.side_effect = RuntimeError("query failed")

    session_local = MagicMock(side_effect=[db_empty, db_with_libs, db_error])
    monkeypatch.setattr(scheduler, "SessionLocal", session_local)

    scheduler.SchedulerService.run_scan_job()
    scheduler.SchedulerService.run_scan_job()
    scheduler.SchedulerService.run_scan_job()

    add_task.assert_any_call(1, force=False)
    add_task.assert_any_call(2, force=False)
    assert add_task.call_count == 2
    db_empty.close.assert_called_once()
    db_with_libs.close.assert_called_once()
    db_error.close.assert_called_once()
    logger.error.assert_called_with("Scheduled Scan Failed: query failed")


def test_reschedule_jobs_does_nothing_in_a_worker_not_running_the_scheduler():
    # Only the worker holding the manager lock runs the scheduler. Elsewhere,
    # jobs added to the stopped scheduler would wait for a start that never comes.
    svc = _service()
    svc._scheduler.running = False
    svc._get_setting_value = MagicMock()

    svc.reschedule_jobs()

    svc._scheduler.remove_all_jobs.assert_not_called()
    svc._scheduler.add_job.assert_not_called()
    svc._get_setting_value.assert_not_called()


def test_reschedule_jobs_adds_interval_sync_and_records_intervals(monkeypatch):
    svc = _service()
    monkeypatch.setattr(
        scheduler.SchedulerService,
        "_TASK_REGISTRY",
        {"scan": {"func": "run_scan_job", "default_interval": "daily", "default_hour": 4, "description": "Library Scan"}},
    )
    svc._get_setting_value = MagicMock(return_value="weekly")

    svc.reschedule_jobs()

    calls = {call.kwargs["id"]: call for call in svc._scheduler.add_job.call_args_list}
    sync = calls["interval_sync"]
    assert sync.args[0] == svc.run_interval_sync_job
    assert sync.kwargs["trigger"].interval.total_seconds() == svc.INTERVAL_SYNC_SECONDS
    assert svc._scheduled_intervals == {"scan": "weekly"}


def test_interval_sync_job_reschedules_only_when_an_interval_changed():
    svc = _service()
    svc._scheduled_intervals = {"scan": "daily"}
    svc.reschedule_jobs = MagicMock()

    svc._read_task_intervals = MagicMock(return_value={"scan": "daily"})
    svc.run_interval_sync_job()
    svc.reschedule_jobs.assert_not_called()

    svc._read_task_intervals = MagicMock(return_value={"scan": "disabled"})
    svc.run_interval_sync_job()
    svc.reschedule_jobs.assert_called_once()


def test_interval_sync_job_logs_failures(monkeypatch):
    svc = _service()
    svc._read_task_intervals = MagicMock(side_effect=RuntimeError("db broke"))
    error = MagicMock()
    monkeypatch.setattr(scheduler.logger, "error", error)

    svc.run_interval_sync_job()

    error.assert_called_once()


def test_running_scheduler_picks_up_interval_changes_saved_by_other_workers(monkeypatch):
    monkeypatch.setattr(
        scheduler.SchedulerService,
        "_TASK_REGISTRY",
        {"scan": {"func": "run_scan_job", "default_interval": "daily", "default_hour": 4, "description": "Library Scan"}},
    )
    monkeypatch.setattr(scheduler.SchedulerService, "INTERVAL_SYNC_SECONDS", 0.1)
    settings = {"system.task.scan.interval": "daily"}

    svc = object.__new__(scheduler.SchedulerService)
    svc._scheduler = BackgroundScheduler()
    svc._get_setting_value = lambda key, default: settings.get(key, default)

    def job_ids():
        return {job.id for job in svc._scheduler.get_jobs()}

    svc.start()
    try:
        assert "scan" in job_ids()

        # Another worker disables the task. Its reschedule_jobs call can't reach
        # this process, so only the interval sync can pick it up.
        settings["system.task.scan.interval"] = "disabled"

        deadline = time.monotonic() + 5
        while "scan" in job_ids() and time.monotonic() < deadline:
            time.sleep(0.05)

        assert job_ids() == {"notification_checks", "interval_sync"}
    finally:
        svc.stop()

