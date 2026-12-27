from unittest.mock import call, patch

import pytest

from tests.factories import create_library_with_root


def test_cleanup_task_queues_job(admin_client):
    with patch("app.api.tasks.scan_manager.add_cleanup_task", return_value={"status": "queued", "job_id": 1}):
        response = admin_client.post("/api/tasks/cleanup")

    assert response.status_code == 200
    assert response.json() == {"status": "queued", "job_id": 1}


def test_backup_task_returns_details(admin_client):
    with patch("app.api.tasks.BackupService.create_backup", return_value={"path": "/tmp/backup.sqlite", "size": 1234}):
        response = admin_client.post("/api/tasks/backup")

    assert response.status_code == 200
    assert response.json() == {
        "message": "Backup created successfully",
        "details": {"path": "/tmp/backup.sqlite", "size": 1234},
    }


def test_refresh_descriptions_task_returns_stats(admin_client):
    with patch("app.api.tasks.MaintenanceService.refresh_reading_list_descriptions", return_value={"updated": 3, "skipped": 1}):
        response = admin_client.post("/api/tasks/refresh-descriptions")

    assert response.status_code == 200
    assert response.json() == {
        "message": "Enrichment complete",
        "stats": {"updated": 3, "skipped": 1},
    }


def test_refresh_colorscapes_counts_only_queued_libraries(admin_client, db):
    create_library_with_root(db, "Colors-1", "/tmp/colors-1")
    create_library_with_root(db, "Colors-2", "/tmp/colors-2")
    db.commit()

    with patch("app.api.tasks.scan_manager.add_thumbnail_task", side_effect=[{"status": "queued"}, {"status": "skipped"}]):
        response = admin_client.post("/api/tasks/refresh-colorscapes")

    assert response.status_code == 200
    assert response.json() == {
        "message": "Queued background processing for 1 libraries.",
        "stats": {"libraries_queued": 1},
    }


@pytest.mark.parametrize(("query", "expected_force"), [("", False), ("?force=true", True)])
def test_refresh_colorscapes_passes_force_to_every_library(admin_client, db, query, expected_force):
    library_a = create_library_with_root(db, "Thumbs-A", "/tmp/thumbs-a")
    library_b = create_library_with_root(db, "Thumbs-B", "/tmp/thumbs-b")
    db.commit()

    with patch("app.api.tasks.scan_manager.add_thumbnail_task", return_value={"status": "queued"}) as mock_thumbs:
        response = admin_client.post(f"/api/tasks/refresh-colorscapes{query}")

    assert response.status_code == 200
    assert response.json()["stats"] == {"libraries_queued": 2}
    assert sorted(mock_thumbs.call_args_list) == sorted([
        call(library_a.id, force=expected_force),
        call(library_b.id, force=expected_force),
    ])


def test_task_routes_are_sync_so_they_run_in_the_threadpool():
    # A backup takes seconds to minutes. An async route would run it on the event
    # loop and stall the whole worker until it finished.
    import inspect
    from app.api.tasks import router

    async_routes = [route.path for route in router.routes if inspect.iscoroutinefunction(route.endpoint)]
    assert async_routes == []
