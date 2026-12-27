from pathlib import Path

from starlette.requests import Request

from app.core.login_backgrounds import STATIC_COVERS
from app.core.templates import templates
from app.main import app
from app.models.comic import Comic, Volume
from app.models.series import Series
from app.services.settings_service import SettingsService
from tests.factories import create_comic, create_library_with_root


def _seed_series_page_data(db, volume_count=1):
    library = create_library_with_root(db, f"Page Test Library {volume_count}", f"/tmp/page-test-library-{volume_count}")
    root = library.active_root
    series = Series(name=f"Page Test Series {volume_count}", library=library)
    db.add(series)

    volumes = []
    for index in range(1, volume_count + 1):
        volume = Volume(series=series, volume_number=index)
        volumes.append(volume)
        db.add(
            Comic(
                volume=volume,
                number="1",
                filename=f"page-test-{volume_count}-{index}.cbz",
                library_root_id=root.id,
                relative_path=f"page-test-{volume_count}-{index}.cbz",
                page_count=10,
            )
        )

    db.commit()
    db.refresh(series)
    for volume in volumes:
        db.refresh(volume)

    return series, volumes


def _render_login_full(**context):
    request = Request({
        "type": "http",
        "method": "GET",
        "path": "/login",
        "headers": [],
        "app": app,
    })
    template_context = {
        "request": request,
        "base_url": "",
        "active_effect": None,
        "login_bg_style": "static_cover",
    }
    template_context.update(context)
    return templates.env.get_template("login_full.html").render(**template_context)


def _storage_mismatch_diagnostics(db, database_url, **kwargs):
    return {
        "status": "storage_mismatch_suspected",
        "status_title": "Storage Mismatch Suspected",
        "status_summary": "Parker can see comics but the database has no libraries configured.",
        "recommended_actions": ["Verify the active storage directory"],
        "comics_root": {"path": "/comics", "path_display": "/comics"},
    }


def test_home_page_shows_welcome_with_upgrade_hint_for_admin_when_storage_looks_mismatched(admin_client, monkeypatch):
    # This is also what a brand new Docker install with comics mounted looks like,
    # so the welcome screen stays and the upgrade case gets a hint instead.
    monkeypatch.setattr("app.routers.pages.collect_startup_diagnostics", _storage_mismatch_diagnostics)

    response = admin_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert "Welcome to Parker!" in body
    assert "/admin/libraries?add=1" in body
    assert '"startupNotice": null' in body
    assert '"isAdmin": true' in body
    assert '"scanPath": "/api/libraries/{library_id}/scan"' in body
    assert "Upgrading Parker?" in body
    assert "/admin/diagnostics" in body


def test_home_page_gives_readers_no_upgrade_hint_when_storage_looks_mismatched(auth_client, monkeypatch):
    monkeypatch.setattr("app.routers.pages.collect_startup_diagnostics", _storage_mismatch_diagnostics)

    response = auth_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert '"upgradeHint": null' in body
    assert '"isAdmin": false' in body
    # Admin API paths are not sent to readers.
    assert '"scanPath": null' in body
    assert "/scan" not in body


def test_home_page_keeps_normal_onboarding_when_startup_state_is_healthy(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.pages.collect_startup_diagnostics",
        lambda db, database_url, **kwargs: {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Healthy",
            "recommended_actions": [],
        },
    )

    response = admin_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert "Welcome to Parker!" in body
    assert '"startupNotice": null' in body
    assert '"upgradeHint": null' in body


def test_home_page_uses_lucide_rail_heading_icons(auth_client):
    response = auth_client.get("/")

    assert response.status_code == 200
    body = response.text
    for icon_name in [
        "book-open",
        "plus-circle",
        "circle-play",
        "library",
        "star",
        "award",
        "zap",
        "flame",
        "dice-5",
        "sparkles",
        "refresh-cw",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    assert "Random Gems" in body
    assert "<span aria-hidden=\"true\">?</span> Random Gems" not in body
    assert "&#9889;</span> Trending" not in body


def test_home_smart_list_default_icon_uses_lucide_fallback(auth_client):
    response = auth_client.get("/")

    assert response.status_code == 200
    body = response.text
    script = Path("static/js/app.js").read_text(encoding="utf-8")

    assert 'x-if="usesDefaultIcon"' in body
    assert 'x-show="!usesDefaultIcon"' in body
    assert 'data-lucide-icon="zap"' in body
    assert "usesDefaultIcon: !list.icon || list.icon === '\\u26A1'" in script
    assert "icon: list.icon || ''" in script


def test_home_page_shows_legacy_default_password_warning_for_admin(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.pages.collect_startup_diagnostics",
        lambda db, database_url, **kwargs: {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Everything looks good.",
            "recommended_actions": [],
            "legacy_default_admin_password_active": True,
        },
    )

    response = admin_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert "Legacy Default Admin Password" in body
    assert "Update Password" in body
    assert "/user/settings" in body
    assert "legacy_default_admin_password_active" in body


def test_admin_dashboard_links_to_diagnostics(admin_client):
    response = admin_client.get("/admin")

    assert response.status_code == 200
    body = response.text
    assert "Diagnostics" in body
    assert "Inspect the active database" in body
    assert 'x-data="versionCheck()"' in body
    assert "Update <span" in body
    for icon_name in [
        "arrow-right",
        "book-open",
        "chart-column",
        "clipboard-list",
        "file-text",
        "folder-open",
        "info",
        "microscope",
        "move-right",
        "settings",
        "users",
        "wrench",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/dashboard.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f4c2",
        "\U0001f465",
        "\U0001f4cb",
        "\U0001f6e0",
        "\u2699",
        "\U0001f4ca",
        "\U0001f4d6",
        "\U0001f4d1",
        "\u27a1",
        "\U0001f52c",
        "\u2139",
        "\u2192",
    ]:
        assert glyph not in template


def test_admin_tasks_page_uses_lucide_icons(admin_client):
    response = admin_client.get("/admin/tasks")

    assert response.status_code == 200
    body = response.text
    assert "System Maintenance" in body
    for icon_name in [
        "circle-check",
        "database",
        "palette",
        "pen-line",
        "refresh-cw",
        "save",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/tasks.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f9f9",
        "\U0001f4be",
        "\U0001f4dd",
        "\U0001f3a8",
        "\u21bb",
        "\u2713",
    ]:
        assert glyph not in template


def test_admin_jobs_page_surfaces_scan_error_details(admin_client):
    response = admin_client.get("/admin/jobs")

    assert response.status_code == 200
    body = response.text
    assert "Active Queue" in body
    assert "Recent History" in body
    assert "jobs.queue" in body
    assert 'data-lucide-icon="clock"' in body
    assert "Scan Errors" in body
    assert "Error Details Unavailable" in body
    assert "selectedJob.summary.error_details" in body
    assert '<div class="text-xs text-gray-400 uppercase">Errors</div>' in body


def test_admin_stats_page_uses_lucide_icons(admin_client):
    response = admin_client.get("/admin/stats")

    assert response.status_code == 200
    body = response.text
    assert "Statistics" in body
    for icon_name in [
        "archive",
        "book-open",
        "chart-column",
        "circle-check",
        "library",
        "users",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/stats.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f465",
        "\U0001f4d6",
        "\u2705",
        "\U0001f4ca",
        "\U0001f4da",
        "\U0001f4be",
    ]:
        assert glyph not in template


def test_admin_reports_index_uses_lucide_icons(admin_client):
    response = admin_client.get("/admin/reports")

    assert response.status_code == 200
    body = response.text
    assert "System Reports" in body
    for icon_name in [
        "archive",
        "arrow-right",
        "copy",
        "heart-pulse",
        "puzzle",
        "triangle-alert",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/reports/index.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f9e9",
        "\U0001f4be",
        "\u2764",
        "\ufe0f",
        "\U0001f46f",
        "\u26a0",
        "\u2192",
    ]:
        assert glyph not in template


def test_admin_report_empty_states_use_lucide_icons(admin_client):
    checks = [
        ("/admin/reports/missing", "Collection Complete!", "party-popper", "app/templates/admin/reports/missing.html", ["\U0001f389"]),
        ("/admin/reports/metadata", "Perfection! No metadata issues found.", "sparkles", "app/templates/admin/reports/metadata.html", ["\u2728"]),
        ("/admin/reports/duplicates", "Clean Library!", "circle-check", "app/templates/admin/reports/duplicates.html", ["\u2728"]),
        ("/admin/reports/corrupt", "Clean Sweep!", "circle-check", "app/templates/admin/reports/corrupt.html", ["\U0001f9f9"]),
    ]

    for path, text, icon_name, template_path, glyphs in checks:
        response = admin_client.get(path)

        assert response.status_code == 200
        assert text in response.text
        assert f'data-lucide-icon="{icon_name}"' in response.text

        template = Path(template_path).read_text(encoding="utf-8")
        for glyph in glyphs:
            assert glyph not in template


def test_admin_migration_page_uses_lucide_static_icons(admin_client):
    response = admin_client.get("/admin/migration")

    assert response.status_code == 200
    body = response.text
    assert "Kavita Migration Tool" in body
    assert "Preview Import" in body
    for icon_name in [
        "circle-play",
        "eye",
        "key-round",
        "triangle-alert",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/migration.html").read_text(encoding="utf-8")
    assert all(ord(char) < 128 for char in template)


def test_admin_about_page_exposes_wiki_and_git_commit(admin_client, monkeypatch):
    monkeypatch.setattr("app.routers.admin.get_build_commit_hash", lambda: "abc123def456")

    response = admin_client.get("/admin/about")

    assert response.status_code == 200
    body = response.text
    assert "https://github.com/parker-server/parker/wiki" in body
    assert "Wiki" in body
    assert "Application Version" in body
    assert "Version Status" in body
    assert 'x-data="versionCheck()"' in body
    assert "Git Commit" in body
    assert "abc123def456" in body
    for icon_name in [
        "book-open",
        "bug",
        "download",
        "heart",
        "sparkles",
        "spider",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/admin/about.html").read_text(encoding="utf-8")
    assert all(ord(char) < 128 for char in template)


def test_admin_version_check_endpoint_reports_update(admin_client, monkeypatch):
    from app.services.version_check import VersionCheckStatus

    monkeypatch.setattr(
        "app.api.stats.get_version_check_status",
        lambda current_version: VersionCheckStatus(
            current_version=current_version,
            latest_tag="v9.9.9",
            latest_version="9.9.9",
            update_available=True,
            status="update_available",
            checked_at="2026-09-17T12:00:00+00:00",
            latest_url="https://github.com/parker-server/parker/tree/v9.9.9",
        ),
    )

    response = admin_client.get("/api/stats/version-check")

    assert response.status_code == 200
    payload = response.json()
    assert payload["current_version"]
    assert payload["latest_tag"] == "v9.9.9"
    assert payload["latest_version"] == "9.9.9"
    assert payload["update_available"] is True
    assert payload["status"] == "update_available"
    assert payload["latest_url"] == "https://github.com/parker-server/parker/tree/v9.9.9"


def test_admin_version_check_endpoint_skips_github_when_checks_are_off(admin_client, db, monkeypatch):
    from app.models.setting import SystemSetting

    def should_not_run(current_version):
        raise AssertionError("GitHub should not be contacted when update checks are off")

    monkeypatch.setattr("app.api.stats.get_version_check_status", should_not_run)
    db.add(SystemSetting(key="server.update_check_enabled", value="false", category="server", data_type="bool"))
    db.commit()

    response = admin_client.get("/api/stats/version-check")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "disabled"
    assert payload["update_available"] is False


def test_admin_build_commit_hash_prefers_environment(monkeypatch):
    from app.core import build_info

    build_info.get_build_commit_hash.cache_clear()
    monkeypatch.setenv("PARKER_BUILD_COMMIT", "feedface1234")

    try:
        assert build_info.get_build_commit_hash() == "feedface1234"
    finally:
        build_info.get_build_commit_hash.cache_clear()


def test_startup_logs_version_and_build_commit(monkeypatch, db, caplog):
    from fastapi.testclient import TestClient

    from app.config import settings

    monkeypatch.setattr("app.main.get_build_commit_hash", lambda: "feedface1234")
    # Act as the manager worker even if a running dev server holds the lock,
    # without touching the real database.
    monkeypatch.setattr("app.main.portalocker.lock", lambda *args: None)
    monkeypatch.setattr("app.main.log_startup_diagnostics", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.main.refresh_query_planner_statistics", lambda *args, **kwargs: False)
    app.state.skip_admin_bootstrap = True

    try:
        with caplog.at_level("INFO", logger="app"):
            with TestClient(app):
                pass
    finally:
        app.state.skip_admin_bootstrap = False

    assert f"Parker v{settings.version} (commit: feedfac)" in caplog.text


def test_startup_reports_a_missing_initial_admin_password_clearly(monkeypatch, caplog):
    from unittest.mock import MagicMock

    import pytest
    from fastapi.testclient import TestClient

    from app.services.admin_bootstrap import AdminBootstrapError

    message = "Parker needs to create the first administrator account, but INITIAL_ADMIN_PASSWORD is not set."

    def missing_password(db, *, app_settings):
        raise AdminBootstrapError(message)

    # Keep startup away from the real database.
    monkeypatch.setattr("app.main.SessionLocal", MagicMock())
    monkeypatch.setattr("app.main.ensure_initial_admin", missing_password)

    # The error handler used to raise UnboundLocalError on `logger`, which hid this message.
    with caplog.at_level("CRITICAL", logger="app"):
        with pytest.raises(AdminBootstrapError, match="INITIAL_ADMIN_PASSWORD is not set"):
            with TestClient(app):
                pass

    assert f"Admin bootstrap failed: {message}" in caplog.text


def _run_app_startup_and_shutdown(monkeypatch, caplog, lock):
    from fastapi.testclient import TestClient

    monkeypatch.setattr("app.main.portalocker.lock", lock)
    monkeypatch.setattr("app.main.log_startup_diagnostics", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.main.refresh_query_planner_statistics", lambda *args, **kwargs: False)
    app.state.skip_admin_bootstrap = True
    try:
        with caplog.at_level("INFO", logger="app"):
            with TestClient(app):
                pass
    finally:
        app.state.skip_admin_bootstrap = False


def _mock_background_services(monkeypatch):
    from unittest.mock import MagicMock

    from app.services.scan_manager import scan_manager
    from app.services.scheduler import scheduler_service
    from app.services.watcher import library_watcher

    services = {}
    for name, service in (("watcher", library_watcher), ("scan_manager", scan_manager), ("scheduler", scheduler_service)):
        start, stop = MagicMock(), MagicMock()
        monkeypatch.setattr(service, "start", start)
        monkeypatch.setattr(service, "stop", stop)
        services[name] = (start, stop)
    return services


def test_startup_starts_every_service_even_when_one_fails(monkeypatch, db, caplog):
    # A missing watched folder used to make the watcher's start raise. A bare
    # except then skipped the scan manager and scheduler and logged only that
    # the worker could not acquire the lock.
    services = _mock_background_services(monkeypatch)
    services["watcher"][0].side_effect = RuntimeError("watched folder is missing")
    services["watcher"][1].side_effect = RuntimeError("watcher was never started")

    _run_app_startup_and_shutdown(monkeypatch, caplog, lambda *args: None)

    for start, stop in services.values():
        start.assert_called_once()
        stop.assert_called_once()
    failures = [record for record in caplog.records if record.levelname == "ERROR" and record.exc_info]
    assert [record.getMessage() for record in failures] == [
        "Library watcher failed to start",
        "Library watcher failed to stop",
    ]
    assert "could not acquire lock" not in caplog.text


def test_startup_skips_services_when_another_worker_holds_the_lock(monkeypatch, db, caplog):
    import portalocker

    services = _mock_background_services(monkeypatch)

    def held_by_another_worker(*args):
        raise portalocker.AlreadyLocked("held by another worker")

    _run_app_startup_and_shutdown(monkeypatch, caplog, held_by_another_worker)

    for start, stop in services.values():
        start.assert_not_called()
        stop.assert_not_called()
    assert "could not acquire lock. Skipping singletons." in caplog.text


def test_admin_diagnostics_page_exposes_support_snapshot_actions(admin_client):
    response = admin_client.get("/admin/diagnostics")

    assert response.status_code == 200
    body = response.text
    assert "Copy Support Snapshot" in body
    assert "Download JSON" in body
    assert "Open Raw JSON" in body
    assert "parker_startup_diagnostics" in body
    assert "git_commit_hash" in body
    assert "document.execCommand('copy')" in body


def test_admin_diagnostics_page_renders_privacy_safe_recent_job_health(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.admin.collect_startup_diagnostics",
        lambda db, database_url, **kwargs: {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Everything looks good.",
            "is_suspicious": False,
            "recommended_actions": [],
            "runtime": {"mode": "local_filesystem", "label": "Local filesystem"},
            "database": {
                "url": "sqlite:///test.db",
                "path": "test.db",
                "exists": True,
                "size_bytes": 0,
                "size_display": "0 B",
                "wal_size_bytes": None,
                "wal_size_display": None,
                "shm_size_bytes": None,
                "shm_size_display": None,
                "alembic_version": "head",
            },
            "counts": {"users": 1, "libraries": 0, "series": 0, "comics": 0},
            "default_admin_present": True,
            "library_sample": [],
            "recent_jobs": [
                {
                    "job_type": "scan",
                    "status": "failed",
                    "scope": "library",
                    "force_scan": True,
                    "created_at": "2026-08-10T12:00:00+00:00",
                    "started_at": "2026-08-10T12:01:00+00:00",
                    "completed_at": "2026-08-10T12:03:00+00:00",
                    "duration_seconds": 120.0,
                    "summary": {"imported": 4, "errors": 1},
                    "has_error": True,
                }
            ],
            "comics_root": {"path": "/comics", "exists": False, "sample": []},
        },
    )

    response = admin_client.get("/admin/diagnostics")

    assert response.status_code == 200
    body = response.text
    assert "Recent Scan Job Health" in body
    assert "Library job" in body
    assert "Forced" in body
    assert "Imported: 4" in body
    assert "Errors: 1" in body
    assert "Error recorded. Details are hidden" in body


def test_admin_diagnostics_page_shows_legacy_default_password_warning(admin_client, monkeypatch):
    def fake_collect_startup_diagnostics(db, database_url, **kwargs):
        assert kwargs["include_security_checks"] is True
        return {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Everything looks good.",
            "is_suspicious": False,
            "recommended_actions": [],
            "runtime": {"mode": "local_filesystem", "label": "Local filesystem"},
            "database": {
                "url": "sqlite:///test.db",
                "path": "test.db",
                "exists": True,
                "size_bytes": 0,
                "size_display": "0 B",
                "wal_size_bytes": None,
                "wal_size_display": None,
                "shm_size_bytes": None,
                "shm_size_display": None,
                "alembic_version": "head",
            },
            "counts": {"users": 1, "libraries": 0, "series": 0, "comics": 0},
            "default_admin_present": True,
            "legacy_default_admin_password_active": True,
            "library_sample": [],
            "comics_root": {"path": "/comics", "exists": False, "sample": []},
        }

    monkeypatch.setattr("app.routers.admin.collect_startup_diagnostics", fake_collect_startup_diagnostics)

    response = admin_client.get("/admin/diagnostics")

    assert response.status_code == 200
    body = response.text
    assert "Security Warning" in body
    assert "Legacy default admin password detected" in body
    assert "Update Password" in body
    assert "/user/settings" in body


def test_admin_diagnostics_page_renders_configured_library_roots(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.admin.collect_startup_diagnostics",
        lambda db, database_url, **kwargs: {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Everything looks good.",
            "is_suspicious": False,
            "recommended_actions": [],
            "runtime": {"mode": "local_filesystem", "label": "Local filesystem"},
            "database": {
                "url": "sqlite:///test.db",
                "path": "test.db",
                "exists": True,
                "size_bytes": 0,
                "size_display": "0 B",
                "wal_size_bytes": None,
                "wal_size_display": None,
                "shm_size_bytes": None,
                "shm_size_display": None,
                "alembic_version": "head",
            },
            "counts": {"users": 1, "libraries": 1, "series": 0, "comics": 0},
            "default_admin_present": True,
            "library_sample": [
                {
                    "name": "Multi Root Library",
                    "path": "C:/Comics/Main",
                    "path_display": "C:/.../Main",
                    "path_exists": True,
                    "root_count": 3,
                    "active_root_count": 2,
                    "roots": [
                        {"id": 1, "path": "C:/Comics/Main", "path_display": "C:/.../Main", "is_active": True, "path_exists": True},
                        {"id": 2, "path": "D:/Comics/Archive", "path_display": "D:/.../Archive", "is_active": True, "path_exists": False},
                        {"id": 3, "path": "E:/Comics/Offline", "path_display": "E:/.../Offline", "is_active": False, "path_exists": None},
                    ],
                }
            ],
            "comics_root": {"path": "/comics", "path_display": "/comics", "exists": False, "sample": [], "sample_count": 0},
        },
    )

    response = admin_client.get("/admin/diagnostics")

    assert response.status_code == 200
    body = response.text
    assert "Privacy Mode" in body
    assert "Reveal Full Paths" in body
    assert "Multi Root Library" in body
    assert "Showing all 1 library" in body
    assert "max-h-96" in body
    assert "2 active / 3 roots" in body
    assert "C:/.../Main" in body
    assert "D:/.../Archive" in body
    assert "E:/.../Offline" in body
    assert "C:/Comics/Main" in body
    assert "D:/Comics/Archive" in body
    assert "E:/Comics/Offline" in body
    assert "Inactive" in body
    assert "Path Found" in body
    assert "Path Missing" in body
    assert "Path Unknown" in body


def test_admin_diagnostics_page_labels_sampled_library_count(admin_client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.admin.collect_startup_diagnostics",
        lambda db, database_url, **kwargs: {
            "status": "healthy",
            "status_title": "Healthy",
            "status_summary": "Everything looks good.",
            "is_suspicious": False,
            "recommended_actions": [],
            "runtime": {"mode": "local_filesystem", "label": "Local filesystem"},
            "database": {
                "url": "sqlite:///test.db",
                "path": "test.db",
                "exists": True,
                "size_bytes": 0,
                "size_display": "0 B",
                "wal_size_bytes": None,
                "wal_size_display": None,
                "shm_size_bytes": None,
                "shm_size_display": None,
                "alembic_version": "head",
            },
            "counts": {"users": 1, "libraries": 12, "series": 0, "comics": 0},
            "default_admin_present": True,
            "library_sample": [
                {"name": f"Library {index}", "path": f"C:/Comics/{index}", "path_exists": True, "roots": []}
                for index in range(1, 6)
            ],
            "comics_root": {"path": "/comics", "exists": False, "sample": []},
        },
    )

    response = admin_client.get("/admin/diagnostics")

    assert response.status_code == 200
    assert "Showing 5 of 12 libraries" in response.text


def test_shared_nav_uses_parker_brand_for_custom_server_display_name(admin_client, monkeypatch):
    def fake_get_system_setting(key, default=None):
        if key == "general.app_name":
            return "Fortress Comics"
        return default

    monkeypatch.setitem(templates.env.globals, "get_system_setting", fake_get_system_setting)

    response = admin_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert 'title="Fortress Comics"' in body
    assert (
        '<span class="truncate bg-gradient-to-r from-blue-400 to-indigo-400 bg-clip-text text-transparent hover:from-blue-300 hover:to-indigo-300" title="Fortress Comics">\n'
        "                            Parker\n"
        "                        </span>"
    ) in body
    assert (
        '<span class="ml-2 rounded-full border border-gray-700 bg-gray-800 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-[0.18em] text-gray-300">'
    ) not in body


def test_login_page_uses_server_display_name_but_keeps_parker_branding(client, monkeypatch):
    def fake_get_system_setting(key, default=None):
        if key == "general.app_name":
            return "Fortress Comics"
        return default

    monkeypatch.setitem(templates.env.globals, "get_system_setting", fake_get_system_setting)

    response = client.get("/login")

    assert response.status_code == 200
    body = response.text
    assert "Fortress Comics" in body
    assert "Powered by" in body
    assert "Parker" in body


def test_login_page_cycles_static_covers(client, db):
    settings_service = SettingsService(db)
    settings_service.initialize_defaults()
    settings_service.update("ui.login_background_style", "cycling_static_covers")

    response = client.get("/login")

    assert response.status_code == 200
    body = response.text
    assert "cycling_static_covers" in body
    assert "/static/img/login-covers/action-comics-1.webp" in body
    assert "/static/img/login-covers/amazing-fantasy-15.webp" in body
    assert "fetchBackgrounds()" not in body
    assert "loadStaticCovers()" in body
    assert "About this cover" not in body


def test_login_page_shuffles_static_cover_cycle(client, db, monkeypatch):
    settings_service = SettingsService(db)
    settings_service.initialize_defaults()
    settings_service.update("ui.login_background_style", "cycling_static_covers")
    cover_filenames = list(STATIC_COVERS)

    def reverse_shuffle(items):
        items.reverse()

    monkeypatch.setattr("app.routers.pages.random.shuffle", reverse_shuffle)

    response = client.get("/login")

    assert response.status_code == 200
    body = response.text
    last_cover_position = body.find(f"/static/img/login-covers/{cover_filenames[-1]}")
    first_cover_position = body.find(f"/static/img/login-covers/{cover_filenames[0]}")
    assert last_cover_position != -1
    assert first_cover_position != -1
    assert last_cover_position < first_cover_position


def test_login_page_treats_legacy_random_covers_as_static_cover_cycling(client, db):
    settings_service = SettingsService(db)
    settings_service.initialize_defaults()
    settings_service.update("ui.login_background_style", "random_covers")

    response = client.get("/login")

    assert response.status_code == 200
    body = response.text
    assert "cycling_static_covers" in body
    assert "random_covers" not in body
    assert "/static/img/login-covers/action-comics-1.webp" in body
    assert "fetchBackgrounds()" not in body


def test_login_page_static_cover_fallback_uses_webp_asset(client, db):
    settings_service = SettingsService(db)
    settings_service.initialize_defaults()
    settings_service.update("ui.login_background_style", "static_cover")
    settings_service.update("ui.login_static_cover", "amazing-fantasy-15.jpg")

    response = client.get("/login")

    assert response.status_code == 200
    body = response.text
    assert "/static/img/login-covers/amazing-fantasy-15.webp" in body
    assert "/static/img/login-covers/amazing-fantasy-15.jpg" not in body


def test_login_page_static_cover_exposes_cover_info_modal():
    cover_filename = "amazing-fantasy-15.webp"

    body = _render_login_full(
        login_static_cover=cover_filename,
        login_static_cover_info=STATIC_COVERS[cover_filename],
    )

    assert 'title="About this cover"' in body
    assert 'aria-label="About this cover"' in body
    assert 'aria-modal="true"' in body
    assert "flex items-center justify-center" in body
    assert "Amazing Fantasy #15 (Spider-Man)" in body
    assert STATIC_COVERS[cover_filename]["description"] in body


def test_admin_settings_page_exposes_quick_navigation(admin_client):
    response = admin_client.get("/admin/settings")

    assert response.status_code == 200
    body = response.text
    assert "Settings Overview" in body
    assert "Jump To" in body
    assert "categorySettingGroups(category)" in body
    assert "Expand All" in body
    assert "Collapse All" in body
    assert 'x-text="setting.key"' not in body


def test_admin_libraries_page_exposes_folder_browser_route(admin_client):
    response = admin_client.get("/admin/libraries")

    assert response.status_code == 200
    body = response.text
    assert "Browse" in body
    assert "libraries.browse" in body
    assert "Relocate" in body
    assert "libraries.relocation_preview" in body
    assert "libraries.relocation_confirm" in body
    assert "scan_recommended" in body
    assert "confirm_blocked" in body
    assert "relocationConfirmBlocked" in body
    assert "relocationSampleSummary" in body
    assert "Showing ${shown.toLocaleString()} of ${total.toLocaleString()}" in body
    assert "Scan Recommended" in body
    assert "startScan(scanLibrary, true)" in body
    assert "Watch Library" in body
    assert "Automatically scan active roots when files are added or changed." in body
    assert "Watch Folder" not in body
    assert "Use Roots to relocate or manage this library's paths safely." not in body
    assert "Library Roots" in body
    assert "libraries.roots_create" in body
    assert "libraries.roots_update" in body
    assert "libraries.roots_delete" in body
    assert "Choose the folder that holds your comics. Parker looks through all of its subfolders." in body
    assert "To add more folders to this library later, use Roots in the library list." in body
    assert "Additional roots can be managed after creation with the Roots link." not in body
    assert "Advanced options" in body
    assert "Reading Lists (AlternateSeries / AlternateNumber)" not in body
    assert "From the AlternateSeries and AlternateNumber fields" in body
    assert 'x-on:change="nameFromFolder()"' in body
    assert "params.get('add') === '1'" in body
    assert "openRootsModal" in body
    assert 'x-on:click="openRelocateModal(lib)"' not in body
    assert "openRelocateModal(roots.library, root)" in body
    assert "delete_comics=true" in body
    assert "roots.library?.is_scanning || roots.adding" in body
    assert "Disable Last Active Root?" in body
    assert "Existing comics will remain visible and readable if their files are reachable" in body


def test_admin_cbl_sources_page_uses_lucide_catalog_icons(admin_client):
    response = admin_client.get("/admin/cbl-sources")

    assert response.status_code == 200
    body = response.text
    assert "CBL Reading Lists" in body
    assert 'data-lucide-icon="file-text"' in body
    assert 'data-lucide-icon="folder-open"' in body

    template = Path("app/templates/admin/cbl_sources.html").read_text(encoding="utf-8")
    assert "\U0001f4c1" not in template
    assert "\U0001f4c4" not in template


def test_timestamp_views_use_shared_utc_local_date_helpers(admin_client):
    checks = [
        ("/admin/users", "window.parker.formatLocalDateTime(dateStr)"),
        ("/admin/jobs", "window.parker.formatLocalDateTime(dateStr)"),
        ("/admin/libraries", "window.parker.formatLocalDateTime(dateStr)"),
        ("/admin/cbl-sources", "window.parker.formatLocalDateTime(dateStr)"),
        ("/user/dashboard", "window.parker.formatLocalDate(dateStr"),
        ("/user/following", "window.parker.formatLocalDate(value"),
        ("/continue-reading", "window.parker.formatLocalDate(item.last_read_at)"),
    ]

    for path, expected in checks:
        response = admin_client.get(path)
        assert response.status_code == 200
        assert expected in response.text


def test_dashboard_top_character_links_to_timeline(auth_client):
    response = auth_client.get("/user/dashboard")

    assert response.status_code == 200
    body = response.text
    assert (
        "window.parker.route('pages.timelines', {}, "
        "`type=character&name=${encodeURIComponent(char.name)}`)"
    ) in body
    assert "field=character&value=${encodeURIComponent(char.name)}&operator=equal" not in body


def test_dashboard_uses_lucide_icons_for_static_markers(auth_client):
    response = auth_client.get("/user/dashboard")

    assert response.status_code == 200
    body = response.text
    for icon_name in [
        "archive",
        "book-open",
        "building-2",
        "calendar-days",
        "flame",
        "folder-open",
        "palette",
        "party-popper",
        "pen-line",
        "plus-circle",
        "rss",
        "shield",
        "theater",
        "zap",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    assert "Smart Filters" in body
    assert 'x-show="!list.icon"' in body
    assert "list.icon || '\\u26A1'" not in body

    template = Path("app/templates/user/dashboard.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f389",
        "\U0001f525",
        "\U0001f4da",
        "\U0001f5c2",
        "\u26A1",
        "\U0001f4c5",
        "\u270D",
        "\U0001f3a8",
        "\U0001f3e2",
        "\U0001f3ad",
        "\U0001f9b8",
        "\U0001f4d6",
        "\U0001f5c3",
        "\U0001f4e1",
    ]:
        assert glyph not in template


def test_shared_datetime_helpers_assume_naive_api_timestamps_are_utc():
    script = Path("static/js/app.js").read_text(encoding="utf-8")

    assert "const parseUtcDate" in script
    assert "normalized = `${trimmed}T00:00:00Z`;" in script
    assert "normalized = `${trimmed.replace(' ', 'T')}Z`;" in script
    assert "formatLocalDateTime" in script
    assert "formatLocalDate" in script


def test_timeline_year_labels_remain_sticky_in_year_and_decade_modes(auth_client):
    response = auth_client.get("/timelines")

    assert response.status_code == 200
    body = response.text
    assert "sticky top-24 text-3xl font-black text-white" in body
    assert "sticky top-24 text-2xl font-black text-white" in body


def test_search_widget_people_results_use_person_detail_handoff(auth_client):
    response = auth_client.get("/")

    assert response.status_code == 200
    body = response.text
    assert 'rowHref(row)' in body
    assert 'field=writer&value=${encodeURIComponent(item.name)}&operator=contains' not in body

    widget = Path("app/templates/partials/search_widget.html").read_text(encoding="utf-8")
    assert 'data-omnibox-icon="people"' in widget
    for icon_name in [
        "archive",
        "book-open",
        "library",
        "map-pin",
        "mask",
        "shield",
        "user",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    for glyph in [
        "\U0001f4da",
        "\U0001f4e6",
        "\U0001f4d6",
        "\U0001f464",
        "\U0001f9b8",
        "\U0001f6e1",
        "\U0001f4cd",
        "\U0001f5c3",
    ]:
        assert glyph not in widget


def test_search_widget_people_results_target_person_pages():
    script = Path("static/js/app.js").read_text(encoding="utf-8")

    assert "case 'people': return route('pages.person_detail', { person_id: row.id });" in script
    assert "creatorRoleFields" not in script


def test_person_page_renders_for_authenticated_user(auth_client):
    response = auth_client.get("/people/123")

    assert response.status_code == 200
    body = response.text
    assert "personDetail()" in body
    assert "people.detail" in body
    assert "View All Credits" in body


def test_advanced_search_page_exposes_full_creator_filter_set(auth_client):
    response = auth_client.get("/search")

    assert response.status_code == 200
    body = response.text
    assert '<option value="letterer">Letterer</option>' in body
    assert '<option value="cover_artist">Cover Artist</option>' in body


def test_advanced_search_page_uses_lucide_saved_search_icons(auth_client):
    response = auth_client.get("/search")

    assert response.status_code == 200
    body = response.text
    for icon_name in ["folder-open", "chevron-down", "save", "zap"]:
        assert f'data-lucide-icon="{icon_name}"' in body

    assert "Load" in body
    assert "Save" in body
    assert "Save to Search Menu" in body
    assert "\U0001f4c2" not in body
    assert "\U0001f4be" not in body
    assert "\u26A1" not in body


def test_collection_reading_list_and_stack_pages_expose_comic_count_labels(auth_client):
    collections_response = auth_client.get("/collections")
    reading_lists_response = auth_client.get("/reading-lists")
    stacks_response = auth_client.get("/stacks")

    assert collections_response.status_code == 200
    assert "col.comic_count || 0" in collections_response.text

    assert reading_lists_response.status_code == 200
    assert "list.comic_count || 0" in reading_lists_response.text

    assert stacks_response.status_code == 200
    assert "list.comic_count || 0" in stacks_response.text


def test_stack_surfaces_use_lucide_icons(auth_client):
    stacks_response = auth_client.get("/stacks")
    stack_detail_response = auth_client.get("/stacks/1")

    assert stacks_response.status_code == 200
    assert stack_detail_response.status_code == 200
    assert 'data-lucide-icon="archive"' in stacks_response.text
    assert 'data-lucide-icon="archive"' in stack_detail_response.text
    assert 'data-lucide-icon="circle-play"' in stack_detail_response.text

    stack_index = Path("app/templates/pull_lists/index.html").read_text(encoding="utf-8")
    stack_detail = Path("app/templates/pull_lists/detail.html").read_text(encoding="utf-8")
    selection_widget = Path("app/templates/partials/selection_widget.html").read_text(encoding="utf-8")
    assert "\U0001f4da" not in stack_index
    assert "\U0001f5c3" not in selection_widget
    assert "\u25b6" not in stack_detail


def test_cover_mural_surfaces_render_and_use_lucide_icons(auth_client):
    murals_response = auth_client.get("/cover-murals")
    mural_detail_response = auth_client.get("/cover-murals/1")

    assert murals_response.status_code == 200
    assert mural_detail_response.status_code == 200
    assert "coverMuralIndex()" in murals_response.text
    assert "coverMuralDetail()" in mural_detail_response.text
    assert "Create a mural here, then select comics from a cover grid" in murals_response.text
    assert "choose Add to Mural from the bulk actions bar" in mural_detail_response.text
    assert 'data-lucide-icon="palette"' in murals_response.text
    assert 'data-lucide-icon="download"' in mural_detail_response.text
    assert 'data-lucide-icon="trash-2"' in mural_detail_response.text
    assert "M3 6h18" in mural_detail_response.text
    assert "Delete Cover Mural?" in mural_detail_response.text
    assert "Editor workspace width" in mural_detail_response.text
    assert "Source-size exports start from the original cover page size" in mural_detail_response.text
    assert "Pixels of horizontal overlap between covers in the same row" in mural_detail_response.text
    assert "Pixels of vertical overlap between rows" in mural_detail_response.text
    assert "H Stack" in mural_detail_response.text
    assert "V Stack" in mural_detail_response.text
    assert "Controls which side paints on top when covers overlap horizontally" in mural_detail_response.text
    assert "Controls which row paints on top when rows overlap vertically" in mural_detail_response.text

    selection_widget = Path("app/templates/partials/selection_widget.html").read_text(encoding="utf-8")
    assert "open-add-to-cover-mural" in selection_widget
    assert 'lucide_icon("palette"' in selection_widget


def test_collection_and_reading_list_surfaces_use_lucide_icons(auth_client):
    collections_response = auth_client.get("/collections")
    reading_lists_response = auth_client.get("/reading-lists")
    collection_detail_response = auth_client.get("/collections/1")
    reading_list_detail_response = auth_client.get("/reading-lists/1")

    assert collections_response.status_code == 200
    assert reading_lists_response.status_code == 200
    assert collection_detail_response.status_code == 200
    assert reading_list_detail_response.status_code == 200
    assert 'data-lucide-icon="library"' in collections_response.text
    assert 'data-lucide-icon="book-open"' in reading_lists_response.text
    assert 'data-lucide-icon="arrow-right"' in collections_response.text
    assert 'data-lucide-icon="arrow-right"' in reading_lists_response.text
    assert 'data-lucide-icon="book-open"' in collection_detail_response.text
    assert 'data-lucide-icon="book-open"' in reading_list_detail_response.text
    assert 'data-lucide-icon="circle-help"' in collection_detail_response.text
    assert 'data-lucide-icon="circle-help"' in reading_list_detail_response.text

    collection_card = Path("app/templates/partials/collection_card.html").read_text(encoding="utf-8")
    reading_list_card = Path("app/templates/partials/reading_list_card.html").read_text(encoding="utf-8")
    collection_detail = Path("app/templates/collections/collection_detail.html").read_text(encoding="utf-8")
    reading_list_detail = Path("app/templates/reading_lists/reading_list_detail.html").read_text(encoding="utf-8")
    assert "\U0001f4da" not in collection_card
    assert "\U0001f4d6" not in reading_list_card
    assert "\U0001f4d6" not in collection_detail
    assert "\U0001f4d6" not in reading_list_detail
    assert "\U0001f937" not in collection_detail
    assert "\U0001f937" not in reading_list_detail
    assert "\u2192" not in collection_card
    assert "\u2192" not in reading_list_card


def test_continue_reading_page_exposes_pagination_controls(auth_client):
    response = auth_client.get("/continue-reading")

    assert response.status_code == 200
    body = response.text
    assert "window.parker.paginationMixin(" in body
    assert "'progress.recent_progress'" in body
    assert "mode: 'infinite'" in body
    assert "x-ref=\"loadSentinel\"" in body
    assert "Page <span class=\"text-white font-bold\" x-text=\"page\"></span> of" in body


def test_reader_page_uses_modular_reader_shell(auth_client):
    response = auth_client.get("/reader/123")

    assert response.status_code == 200
    body = response.text
    assert "window.createReader({ comicId: 123 })" in body
    assert "/static/js/reader.js" in body
    assert 'x-on:click="toggleViewMode()"' in body
    assert 'data-magnifier-toggle' in body
    assert 'data-reader-magnifier' in body
    assert 'data-fullscreen-toggle' in body
    assert 'data-keyboard-shortcuts-toggle' in body
    assert 'data-keyboard-shortcuts-modal' in body
    assert 'data-ui-lock-toggle' in body
    assert 'data-settings-toggle' in body
    assert 'data-double-page-setting' in body
    assert 'data-reader-toolbar-menu-toggle' in body
    assert 'data-reader-toolbar-shortcuts' in body
    assert 'data-reader-toolbar-fullscreen' in body
    for icon_name in [
        "chevron-left",
        "chevron-right",
        "skip-back",
        "skip-forward",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body
    for control_title in [
        "Previous issue",
        "Previous page",
        "Next page",
        "Next issue",
        "Image fit mode",
    ]:
        assert f'title="{control_title}"' in body
    assert 'data-fit-mode-control' in body
    assert 'x-show="readingMode === \'paged\'"' in body

    reader_controls = Path("app/templates/reader/partials/_reader_controls.html").read_text(encoding="utf-8")
    for entity in ["&#9198;", "&#9664;", "&#9654;", "&#9197;"]:
        assert entity not in reader_controls


def test_cover_browser_page_exposes_start_comic_id(auth_client):
    default_response = auth_client.get("/browse/series/123")
    response = auth_client.get("/browse/series/123?start_comic_id=456&return_to=%2Fcomics%2F456")
    stack_response = auth_client.get("/browse/pull_list/123")

    assert default_response.status_code == 200
    assert "startComicId: 0" in default_response.text
    assert "returnTo: null" in default_response.text
    assert response.status_code == 200
    assert "startComicId: 456" in response.text
    assert 'returnTo: "/comics/456"' in response.text
    assert stack_response.status_code == 200
    assert "contextLabel: 'Stack'" in stack_response.text


def test_comic_detail_page_gates_file_location_and_uses_lucide_read_icons(auth_client, db, normal_user):
    library = create_library_with_root(db, "Comic Detail Page Library", "/tmp/comic-detail-page-library")
    series = Series(name="Comic Detail Page Series", library=library)
    volume = Volume(series=series, volume_number=1)
    db.add_all([series, volume])
    db.flush()
    comic = create_comic(
        db,
        volume,
        library.active_root,
        "comic-detail-page-1.cbz",
        number="1",
        title="Comic Detail Page Issue",
        filename="comic-detail-page-1.cbz",
    )

    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(f"/comics/{comic.id}")

    assert response.status_code == 200
    body = response.text
    assert 'x-show="comic?.file_path"' in body
    assert 'x-text="comic?.file_path"' in body
    assert 'data-lucide-icon="circle-play"' in body
    assert 'data-lucide-icon="book-open"' in body
    assert 'data-lucide-icon="circle-check"' in body
    assert 'data-lucide-icon="circle-help"' in body
    assert 'data-lucide-icon="circle-x"' in body
    assert 'data-lucide-icon="eye-off"' in body

    comic_detail = Path("app/templates/comics/comic_detail.html").read_text(encoding="utf-8")
    read_comic_button = Path("app/templates/partials/read_comic_button.html").read_text(encoding="utf-8")
    assert 'lucide_icon("circle-play", "h-7 w-7 flex-shrink-0")' in read_comic_button
    assert 'lucide_icon("book-open", "h-7 w-7 flex-shrink-0")' in read_comic_button
    assert "\U0001f937" not in comic_detail
    assert "\u2705" not in comic_detail
    assert "\u274c" not in comic_detail
    assert "\U0001f4d6" not in read_comic_button
    assert "\u25b6" not in read_comic_button
    assert "\U0001f453" not in read_comic_button


def test_libraries_page_gates_library_path_on_api_payload(auth_client):
    response = auth_client.get("/libraries")

    assert response.status_code == 200
    body = response.text
    assert 'x-show="lib.path"' in body
    assert 'x-text="lib.path"' in body
    assert 'data-lucide-icon="book-open"' in body

    libraries_index = Path("app/templates/libraries/index.html").read_text(encoding="utf-8")
    assert "\U0001f4da" not in libraries_index


def test_series_page_redirects_to_single_volume_when_setting_enabled(admin_client, db, monkeypatch):
    series, volumes = _seed_series_page_data(db)
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: True)

    response = admin_client.get(f"/series/{series.id}", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"].endswith(f"/volumes/{volumes[0].id}")


def test_series_page_show_series_query_skips_single_volume_redirect(admin_client, db, monkeypatch):
    series, _ = _seed_series_page_data(db)
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: True)

    response = admin_client.get(f"/series/{series.id}?show_series=1", follow_redirects=False)

    assert response.status_code == 200
    assert "seriesDetail()" in response.text
    assert "series.details" in response.text
    assert "series?.details" not in response.text


def test_series_page_groups_admin_actions_in_labeled_pill(admin_client, db, monkeypatch):
    series, _ = _seed_series_page_data(db)
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: False)

    response = admin_client.get(f"/series/{series.id}", follow_redirects=False)

    assert response.status_code == 200
    body = response.text
    assert 'title="Admin functions"' in body
    assert ">Admin<" in body
    assert 'aria-label="Regenerate thumbnails"' in body


def test_series_page_keeps_multi_volume_series_when_setting_enabled(admin_client, db, monkeypatch):
    series, _ = _seed_series_page_data(db, volume_count=2)
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: True)

    response = admin_client.get(f"/series/{series.id}", follow_redirects=False)

    assert response.status_code == 200
    assert "seriesDetail()" in response.text
    assert "series.details" in response.text
    assert "series?.details" not in response.text


def test_volume_page_series_breadcrumb_uses_series_escape_hatch(admin_client, db):
    _, volumes = _seed_series_page_data(db)

    response = admin_client.get(f"/volumes/{volumes[0].id}")

    assert response.status_code == 200
    body = response.text
    assert "?show_series=1" in body
    assert "recommendationLanes" in body
    assert "loadRecommendationsForSingleVolumeSeries()" in body
    assert "series_volume_count !== 1" in body
    assert "series.recommendations" in body
    assert "volumes.details" in body
    assert "volume?.details" not in body


def test_series_and_volume_read_controls_use_lucide_icons(admin_client, db, monkeypatch):
    series, volumes = _seed_series_page_data(db)
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: False)

    series_response = admin_client.get(f"/series/{series.id}", follow_redirects=False)
    volume_response = admin_client.get(f"/volumes/{volumes[0].id}")

    assert series_response.status_code == 200
    assert volume_response.status_code == 200
    for body in [series_response.text, volume_response.text]:
        assert 'data-lucide-icon="circle-play"' in body
        assert 'data-lucide-icon="book-open"' in body
        assert 'data-lucide-icon="circle-help"' in body
        assert "Start Reading" in body
        assert "Continue" in body

    series_template = Path("app/templates/comics/series_detail.html").read_text(encoding="utf-8")
    volume_template = Path("app/templates/comics/volume_detail.html").read_text(encoding="utf-8")
    read_series_button = Path("app/templates/partials/read_series_button.html").read_text(encoding="utf-8")
    read_volume_button = Path("app/templates/partials/read_volume_button.html").read_text(encoding="utf-8")
    for template in [series_template, volume_template, read_series_button, read_volume_button]:
        assert "\U0001f4d6" not in template
        assert "\u25b6" not in template
        assert "\U0001f937" not in template

    assert "\U0001f4da" not in series_template


def test_user_settings_page_uses_lucide_status_icons(auth_client):
    response = auth_client.get("/user/settings")

    assert response.status_code == 200
    body = response.text
    assert "Account Settings" in body
    assert 'data-lucide-icon="circle-check"' in body
    assert 'data-lucide-icon="circle-x"' in body

    template = Path("app/templates/user/settings.html").read_text(encoding="utf-8")
    assert "\u2705" not in template
    assert "\u274c" not in template


def test_user_year_in_review_page_uses_lucide_icons(auth_client):
    response = auth_client.get("/user/year-in-review")

    assert response.status_code == 200
    body = response.text
    for icon_name in [
        "book-open",
        "calendar-days",
        "clock",
        "flame",
        "palette",
        "pen-line",
        "shield",
        "target",
        "theater",
        "trophy",
    ]:
        assert f'data-lucide-icon="{icon_name}"' in body

    template = Path("app/templates/user/year_in_review.html").read_text(encoding="utf-8")
    for glyph in [
        "\U0001f4da",
        "\U0001f4d6",
        "\u270d",
        "\U0001f3a8",
        "\U0001f3ad",
        "\U0001f9b8",
        "\U0001f4c5",
        "\U0001f525",
        "\U0001f3c6",
        "\u23f0",
        "\U0001f3af",
    ]:
        assert glyph not in template


def test_series_page_background_uses_the_same_cover_as_the_series_api(admin_client, db, monkeypatch):
    # Volume 1 starts at #100 (Captain America 1968); volume 2 has a #1
    library = create_library_with_root(db, "Background Cover Library", "/tmp/background-cover")
    series = Series(name="Background Cover Captain", library=library)
    first = Volume(series=series, volume_number=1)
    second = Volume(series=series, volume_number=2)
    db.add_all([series, first, second])
    db.flush()
    hundred = create_comic(db, first, library.active_root, "bg-v1-100.cbz", filename="bg-v1-100.cbz", number="100", year=1968)
    create_comic(db, second, library.active_root, "bg-v2-1.cbz", filename="bg-v2-1.cbz", number="1", year=1996)
    db.commit()
    monkeypatch.setattr("app.routers.pages.get_cached_setting", lambda key, default=None: False)

    response = admin_client.get(f"/series/{series.id}", follow_redirects=False)

    assert response.status_code == 200
    assert f'const cid = "{hundred.id}";' in response.text
    assert admin_client.get(f"/api/series/{series.id}").json()["first_issue_id"] == hundred.id


def _sign_in_with_request_state(user):
    """Like get_current_user: keep the user's appearance on the request so templates can read their theme."""
    from app.api.deps import get_current_user

    def current_user(request: Request):
        request.state.appearance = user.appearance
        return user

    app.dependency_overrides[get_current_user] = current_user


def _theme_settings(monkeypatch, **values):
    from app.core import setting_keys

    settings = {
        setting_keys.FEATURES_USER_THEMES_ENABLED: values.get("enabled", True),
        setting_keys.UI_DEFAULT_THEME: values.get("default_theme", "default"),
        setting_keys.UI_DEFAULT_ACCENT: values.get("default_accent", "blue"),
    }
    monkeypatch.setattr(
        "app.core.templates.get_cached_setting",
        lambda key, default=None: settings.get(key, default),
    )


def test_pages_render_the_users_theme(client, db, normal_user, monkeypatch):
    normal_user.appearance = {"theme": "noir", "accent": "cyan"}
    db.commit()
    _sign_in_with_request_state(normal_user)
    _theme_settings(monkeypatch)

    response = client.get("/user/dashboard")

    assert response.status_code == 200
    assert '<html lang="en" data-theme="noir" data-accent="cyan">' in response.text


def test_pages_use_the_server_default_when_user_themes_are_off(client, db, normal_user, monkeypatch):
    normal_user.appearance = {"theme": "noir", "accent": "cyan"}
    db.commit()
    _sign_in_with_request_state(normal_user)
    _theme_settings(monkeypatch, enabled=False, default_theme="midnight", default_accent="violet")

    response = client.get("/user/dashboard")

    assert '<html lang="en" data-theme="midnight" data-accent="violet">' in response.text


def test_reader_always_uses_the_default_theme(client, db, normal_user, monkeypatch):
    library = create_library_with_root(db, "Theme Library", "/tmp/theme-library")
    series = Series(name="Theme Series", library=library)
    volume = Volume(series=series, volume_number=1)
    db.add_all([series, volume])
    db.commit()
    comic = create_comic(db, volume, library.active_root, "theme-reader.cbz", filename="theme-reader.cbz", page_count=2)
    normal_user.appearance = {"theme": "noir", "accent": "cyan"}
    normal_user.accessible_libraries.append(library)
    db.commit()
    _sign_in_with_request_state(normal_user)
    _theme_settings(monkeypatch)

    response = client.get(f"/reader/{comic.id}")

    assert response.status_code == 200
    assert '<html lang="en" data-theme="default" data-accent="blue">' in response.text


def test_user_settings_shows_appearance_unless_user_themes_are_off(auth_client, db):
    from app.core import setting_keys
    from app.models.setting import SystemSetting

    shown = auth_client.get("/user/settings")
    assert 'id="appearance"' in shown.text
    assert 'data-theme-option="newsprint"' in shown.text
    assert 'data-accent-option="emerald"' in shown.text

    db.add(SystemSetting(
        key=setting_keys.FEATURES_USER_THEMES_ENABLED, value="false", category="features", data_type="bool",
    ))
    db.commit()

    hidden = auth_client.get("/user/settings")
    assert hidden.status_code == 200
    assert 'id="appearance"' not in hidden.text


def test_admin_page_routes_are_sync_so_they_run_in_the_threadpool():
    # Every admin page checks the user in the database and renders a template. An
    # async route would do that work on the event loop and stall the whole worker.
    import inspect
    from app.routers.admin import router

    async_routes = [route.path for route in router.routes if inspect.iscoroutinefunction(route.endpoint)]
    assert async_routes == []
