from datetime import datetime, timezone, timedelta

from app.models.comic import Comic, Volume
from app.models.reading_progress import ReadingProgress
from app.models.series import Series
from tests.factories import create_comic, create_library_with_root


def _seed_progress_data(db, *, lib_name: str, series_name: str, user=None):
    """Seed two comics in a library that `user` can access. Without a user, nobody but admins can."""
    library = create_library_with_root(db, lib_name, f"/tmp/{lib_name}")
    if user is not None:
        user.accessible_libraries.append(library)
    root = library.active_root
    series = Series(name=series_name, library=library)
    volume = Volume(series=series, volume_number=1)

    db.add_all([series, volume])
    db.flush()

    first = create_comic(
        db, volume, root, f"{series_name}-1.cbz",
        number="1", title=f"{series_name} #1", year=2024, filename=f"{series_name}-1.cbz", page_count=10,
    )
    second = create_comic(
        db, volume, root, f"{series_name}-2.cbz",
        number="2", title=f"{series_name} #2", year=2025, filename=f"{series_name}-2.cbz", page_count=12,
    )

    db.commit()

    for obj in (library, series, volume, first, second):
        db.refresh(obj)

    return {
        "library": library,
        "series": series,
        "volume": volume,
        "first": first,
        "second": second,
    }


def _seed_age_filtered_progress_data(db, normal_user):
    library = create_library_with_root(db, "progress-age-lib", "/tmp/progress-age-lib")
    normal_user.accessible_libraries.append(library)
    root = library.active_root

    safe_series = Series(name="Safe Progress Series", library=library)
    safe_volume = Volume(series=safe_series, volume_number=1)
    safe_comic = Comic(
        volume=safe_volume,
        number="1",
        title="Safe Progress Comic",
        age_rating="Teen",
        filename="safe-progress.cbz",
        library_root_id=root.id,
        relative_path="safe-progress.cbz",
        page_count=10,
    )

    banned_series = Series(name="Banned Progress Series", library=library)
    banned_volume = Volume(series=banned_series, volume_number=1)
    banned_comic = Comic(
        volume=banned_volume,
        number="1",
        title="Banned Progress Comic",
        age_rating="Mature 17+",
        filename="banned-progress.cbz",
        library_root_id=root.id,
        relative_path="banned-progress.cbz",
        page_count=10,
    )

    db.add_all([safe_series, safe_volume, safe_comic, banned_series, banned_volume, banned_comic])
    db.flush()

    db.add_all([
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=safe_comic.id,
            current_page=3,
            total_pages=10,
            completed=False,
            last_read_at=datetime.now(timezone.utc) - timedelta(days=1),
        ),
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=banned_comic.id,
            current_page=4,
            total_pages=10,
            completed=False,
            last_read_at=datetime.now(timezone.utc),
        ),
    ])

    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    return {
        "safe_comic": safe_comic,
        "banned_comic": banned_comic,
    }


def test_get_comic_progress_returns_empty_when_missing(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-empty", series_name="Empty Progress", user=normal_user)

    response = auth_client.get(f"/api/progress/{data['first'].id}")

    assert response.status_code == 200
    assert response.json() == {"comic_id": data["first"].id, "has_progress": False}


def test_update_comic_progress_success(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-update", series_name="Update Progress", user=normal_user)

    response = auth_client.post(
        f"/api/progress/{data['first'].id}",
        json={"current_page": 9, "total_pages": 10},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["comic_id"] == data["first"].id
    assert payload["completed"] is True
    assert payload["progress_percentage"] == 100.0


def test_update_comic_progress_missing_comic_returns_404(auth_client):
    response = auth_client.post("/api/progress/99999", json={"current_page": 1})

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()

def test_update_comic_progress_restricted_comic_returns_403(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-update-restricted", series_name="Update Restricted", user=normal_user)

    data["first"].age_rating = "Mature 17+"
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    response = auth_client.post(
        f"/api/progress/{data['first'].id}",
        json={"current_page": 1, "total_pages": 10},
    )

    assert response.status_code == 403
    assert "restricted" in response.json()["detail"].lower()

def test_update_comic_progress_service_value_error_returns_404(auth_client, db, normal_user, monkeypatch):
    data = _seed_progress_data(db, lib_name="progress-update-value-error", series_name="Update Value Error", user=normal_user)

    def _raise_value_error(*_args, **_kwargs):
        raise ValueError("service validation failed")

    monkeypatch.setattr("app.api.progress.ReadingProgressService.update_progress", _raise_value_error)

    response = auth_client.post(
        f"/api/progress/{data['first'].id}",
        json={"current_page": 1, "total_pages": 10},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "service validation failed"


def test_update_comic_progress_unexpected_error_returns_500(auth_client, db, normal_user, monkeypatch):
    data = _seed_progress_data(db, lib_name="progress-update-error", series_name="Update Error", user=normal_user)

    def _raise_runtime_error(*_args, **_kwargs):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr("app.api.progress.ReadingProgressService.update_progress", _raise_runtime_error)

    response = auth_client.post(
        f"/api/progress/{data['first'].id}",
        json={"current_page": 1, "total_pages": 10},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "unexpected failure"


def test_mark_read_then_unread_flow(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-read", series_name="Read Flow", user=normal_user)

    mark_read = auth_client.post(f"/api/progress/{data['second'].id}/mark-read")
    assert mark_read.status_code == 200
    assert mark_read.json() == {"comic_id": data["second"].id, "completed": True, "message": "Comic marked as read"}

    get_progress = auth_client.get(f"/api/progress/{data['second'].id}")
    assert get_progress.status_code == 200
    assert get_progress.json()["has_progress"] is True
    assert get_progress.json()["completed"] is True

    mark_unread = auth_client.delete(f"/api/progress/{data['second'].id}")
    assert mark_unread.status_code == 200
    assert mark_unread.json() == {"comic_id": data["second"].id, "message": "Comic marked as unread"}

    get_progress_after = auth_client.get(f"/api/progress/{data['second'].id}")
    assert get_progress_after.status_code == 200
    assert get_progress_after.json() == {"comic_id": data["second"].id, "has_progress": False}


def test_mark_comic_as_read_missing_comic_returns_404(auth_client):
    response = auth_client.post("/api/progress/99999/mark-read")

    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()

def test_mark_comic_as_read_restricted_comic_returns_403(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-read-restricted", series_name="Read Restricted", user=normal_user)

    data["second"].age_rating = "Mature 17+"
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    response = auth_client.post(f"/api/progress/{data['second'].id}/mark-read")

    assert response.status_code == 403
    assert "restricted" in response.json()["detail"].lower()

def test_mark_comic_as_read_service_value_error_returns_404(auth_client, db, normal_user, monkeypatch):
    data = _seed_progress_data(db, lib_name="progress-read-value-error", series_name="Read Value Error", user=normal_user)

    def _raise_value_error(*_args, **_kwargs):
        raise ValueError("service mark-read failed")

    monkeypatch.setattr("app.api.progress.ReadingProgressService.mark_as_read", _raise_value_error)

    response = auth_client.post(f"/api/progress/{data['second'].id}/mark-read")

    assert response.status_code == 404
    assert response.json()["detail"] == "service mark-read failed"


def test_mark_comic_as_unread_unexpected_error_returns_500(auth_client, db, normal_user, monkeypatch):
    data = _seed_progress_data(db, lib_name="progress-unread-error", series_name="Unread Error", user=normal_user)

    def _raise_runtime_error(*_args, **_kwargs):
        raise RuntimeError("failed to mark unread")

    monkeypatch.setattr("app.api.progress.ReadingProgressService.mark_as_unread", _raise_runtime_error)

    response = auth_client.delete(f"/api/progress/{data['first'].id}")

    assert response.status_code == 500
    assert response.json()["detail"] == "failed to mark unread"


def test_recent_progress_filters_completed_and_in_progress(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-filter", series_name="Filter Progress", user=normal_user)

    db.add_all([
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["first"].id,
            current_page=9,
            total_pages=10,
            completed=True,
        ),
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["second"].id,
            current_page=4,
            total_pages=12,
            completed=False,
        ),
    ])
    db.commit()

    completed_response = auth_client.get("/api/progress/?filter=completed")
    assert completed_response.status_code == 200
    completed_payload = completed_response.json()
    assert completed_payload["filter"] == "completed"
    assert completed_payload["total"] == 1
    assert completed_payload["results"][0]["comic_id"] == data["first"].id

    in_progress_response = auth_client.get("/api/progress/?filter=in_progress")
    assert in_progress_response.status_code == 200
    in_progress_payload = in_progress_response.json()
    assert in_progress_payload["filter"] == "in_progress"
    assert in_progress_payload["total"] == 1
    assert in_progress_payload["results"][0]["comic_id"] == data["second"].id


def test_recent_progress_paginates_results(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-pagination", series_name="Pagination Progress", user=normal_user)

    third = create_comic(
        db, data["volume"], data["library"].active_root, "Pagination-3.cbz",
        number="3", title="Pagination Progress #3", year=2026, filename="Pagination-3.cbz", page_count=14,
    )

    now = datetime.now(timezone.utc)
    db.add_all([
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["first"].id,
            current_page=9,
            total_pages=10,
            completed=True,
            last_read_at=now - timedelta(minutes=3),
        ),
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["second"].id,
            current_page=8,
            total_pages=12,
            completed=True,
            last_read_at=now - timedelta(minutes=2),
        ),
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=third.id,
            current_page=13,
            total_pages=14,
            completed=True,
            last_read_at=now - timedelta(minutes=1),
        ),
    ])
    db.commit()

    response = auth_client.get("/api/progress/?filter=completed&page=2&size=2")

    assert response.status_code == 200
    payload = response.json()
    assert payload["filter"] == "completed"
    assert payload["page"] == 2
    assert payload["size"] == 2
    assert payload["total"] == 3
    assert len(payload["items"]) == 1
    assert len(payload["results"]) == 1
    assert payload["results"][0]["comic_id"] == data["first"].id
    assert payload["items"][0]["comic_id"] == data["first"].id


def test_on_deck_only_returns_started_unfinished_items(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-deck", series_name="Deck Progress", user=normal_user)

    db.add_all([
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["first"].id,
            current_page=3,
            total_pages=10,
            completed=False,
        ),
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["second"].id,
            current_page=0,
            total_pages=12,
            completed=False,
        ),
    ])
    db.commit()

    response = auth_client.get("/api/progress/on-deck?limit=10")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["comic_id"] == data["first"].id


def test_on_deck_applies_age_filter_for_safe_items(auth_client, db, normal_user):
    data = _seed_progress_data(db, lib_name="progress-age-deck", series_name="Age Deck", user=normal_user)

    data["first"].age_rating = "Teen"
    data["second"].age_rating = "Teen"

    db.add(
        ReadingProgress(
            user_id=normal_user.id,
            comic_id=data["first"].id,
            current_page=3,
            total_pages=10,
            completed=False,
            last_read_at=datetime.now(timezone.utc),
        )
    )

    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    response = auth_client.get("/api/progress/on-deck?limit=10")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["comic_id"] == data["first"].id


def test_on_deck_hides_only_the_age_restricted_series(auth_client, db, normal_user):
    """A restricted comic elsewhere on the server must not empty the whole list."""
    data = _seed_age_filtered_progress_data(db, normal_user)

    response = auth_client.get("/api/progress/on-deck")

    assert response.status_code == 200
    assert [item["comic_id"] for item in response.json()] == [data["safe_comic"].id]


def test_recent_progress_excludes_age_restricted_series(auth_client, db, normal_user):
    data = _seed_age_filtered_progress_data(db, normal_user)

    response = auth_client.get("/api/progress/?filter=in_progress")

    assert response.status_code == 200
    payload = response.json()
    assert payload["filter"] == "in_progress"
    assert payload["total"] == 1
    assert payload["results"][0]["comic_id"] == data["safe_comic"].id


def test_progress_writes_reject_comics_in_inaccessible_libraries(auth_client, db):
    data = _seed_progress_data(db, lib_name="progress-hidden-write", series_name="Hidden Write")
    comic_id = data["first"].id

    update = auth_client.post(f"/api/progress/{comic_id}", json={"current_page": 2, "total_pages": 10})
    mark_read = auth_client.post(f"/api/progress/{comic_id}/mark-read")

    assert update.status_code == 404
    assert mark_read.status_code == 404
    assert db.query(ReadingProgress).count() == 0


def test_progress_lists_hide_comics_in_inaccessible_libraries(auth_client, db, normal_user):
    """Progress saved before access was taken away stays hidden."""
    hidden = _seed_progress_data(db, lib_name="progress-hidden-list", series_name="Hidden List")
    visible = _seed_progress_data(db, lib_name="progress-visible-list", series_name="Visible List", user=normal_user)
    db.add_all([
        ReadingProgress(user_id=normal_user.id, comic_id=comic.id, current_page=3, total_pages=10, completed=False)
        for comic in (hidden["first"], visible["first"])
    ])
    db.commit()

    history = auth_client.get("/api/progress/").json()
    on_deck = auth_client.get("/api/progress/on-deck").json()

    assert history["total"] == 1
    assert [item["comic_id"] for item in history["items"]] == [visible["first"].id]
    assert [item["comic_id"] for item in on_deck] == [visible["first"].id]


def test_progress_admin_can_update_any_library(admin_client, db):
    data = _seed_progress_data(db, lib_name="progress-admin", series_name="Admin Progress")

    response = admin_client.post(f"/api/progress/{data['first'].id}", json={"current_page": 2, "total_pages": 10})

    assert response.status_code == 200
    assert admin_client.get("/api/progress/").json()["total"] == 1
