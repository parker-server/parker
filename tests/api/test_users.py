from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.api.users import MAX_AVATAR_SIZE_BYTES, get_stats_service
from app.core import setting_keys
from app.core.security import get_password_hash, verify_password
from app.main import app
from app.models.comic import Comic, Volume
from app.models.pull_list import PullList, PullListItem
from app.models.reading_progress import ReadingProgress
from app.models.series import Series
from app.models.setting import SystemSetting
from app.models.user import User
from app.services.opds_tokens import OPDS_TOKEN_PREFIX
from tests.factories import create_library_with_root


def _seed_user_activity(db, user):
    library = create_library_with_root(db, "Dash Library", "/tmp/dash-lib")
    user.accessible_libraries.append(library)
    root = library.active_root
    series = Series(name="Dashboard Series", library=library)
    volume = Volume(series=series, volume_number=1)
    comic = Comic(
        volume=volume,
        number="1",
        title="Dashboard Issue",
        filename="dashboard.cbz",
        library_root_id=root.id,
        relative_path="dashboard.cbz",
        page_count=10,
    )
    pull_list = PullList(user_id=user.id, name="Weekly Pulls")

    db.add_all([series, volume, comic, pull_list])
    db.flush()

    pull_item = PullListItem(pull_list_id=pull_list.id, comic_id=comic.id, sort_order=0)
    progress = ReadingProgress(
        user_id=user.id,
        comic_id=comic.id,
        current_page=3,
        total_pages=10,
        completed=False,
    )

    db.add_all([pull_item, progress])
    db.commit()


def test_user_dashboard_returns_expected_sections(auth_client, db, normal_user):
    _seed_user_activity(db, normal_user)

    with patch("app.api.users.SettingsService.get", return_value=True), \
         patch("app.api.users.StatisticsService.get_dashboard_payload", return_value={"stats": {"issues_read": 1}, "active_streak": 0}):
        response = auth_client.get("/api/users/me/dashboard")

    assert response.status_code == 200
    payload = response.json()
    assert payload["opds_enabled"] is True
    assert payload["user"]["username"] == normal_user.username
    assert payload["user"]["social_insights_enabled"] is True
    assert len(payload["pull_lists"]) == 1
    assert payload["pull_lists"][0]["name"] == "Weekly Pulls"
    assert payload["pull_lists"][0]["count"] == 1
    assert len(payload["continue_reading"]) == 1


def test_user_dashboard_hides_comics_in_inaccessible_libraries(auth_client, db, normal_user):
    _seed_user_activity(db, normal_user)
    normal_user.accessible_libraries.clear()
    db.commit()

    response = auth_client.get("/api/users/me/dashboard")

    assert response.status_code == 200
    payload = response.json()
    assert [(item["name"], item["count"]) for item in payload["pull_lists"]] == [("Weekly Pulls", 0)]
    assert payload["continue_reading"] == []


def test_user_dashboard_page_shows_base_aware_opds_url(auth_client):
    response = auth_client.get("/user/dashboard")

    assert response.status_code == 200
    assert "window.parker.url('/opds/')" in response.text
    assert "/api/opds/" not in response.text
    assert "document.execCommand('copy')" in response.text
    assert "Update Avatar" in response.text
    assert "@cancel=\"clearAvatarPicker($event)\"" in response.text
    assert "Manage Keys" in response.text
    assert "pages.user_opds_keys" in response.text
    assert "createOpdsToken" not in response.text


def test_user_opds_keys_page_shows_key_manager(auth_client):
    with patch("app.routers.pages.SettingsService.get", return_value=True):
        response = auth_client.get("/user/opds-keys")

    assert response.status_code == 200
    assert "OPDS Keys" in response.text
    assert "window.parker.url('/opds/')" in response.text
    assert "users.list_opds_tokens" in response.text
    assert "users.create_opds_token" in response.text
    assert "users.revoke_opds_token" in response.text
    assert "document.execCommand('copy')" in response.text


def test_user_opds_keys_page_hidden_when_opds_disabled(auth_client):
    with patch("app.routers.pages.SettingsService.get", return_value=False):
        response = auth_client.get("/user/opds-keys")

    assert response.status_code == 404


def test_user_settings_opds_access_respects_opds_setting(auth_client):
    with patch("app.routers.pages.SettingsService.get", return_value=False):
        disabled = auth_client.get("/user/settings")

    assert disabled.status_code == 200
    assert "OPDS Access" not in disabled.text
    assert "pages.user_opds_keys" not in disabled.text

    with patch("app.routers.pages.SettingsService.get", return_value=True):
        enabled = auth_client.get("/user/settings")

    assert enabled.status_code == 200
    assert "OPDS Access" in enabled.text
    assert "pages.user_opds_keys" in enabled.text


def test_user_opds_token_api_flow(auth_client):
    with patch("app.api.users.SettingsService.get", return_value=True):
        initial = auth_client.get("/api/users/me/opds-tokens")

    assert initial.status_code == 200
    assert initial.json() == []

    with patch("app.api.users.SettingsService.get", return_value=True):
        created = auth_client.post("/api/users/me/opds-tokens", json={"name": " Tablet Reader "})

    assert created.status_code == 200
    created_payload = created.json()
    assert created_payload["name"] == "Tablet Reader"
    assert created_payload["token"].startswith(OPDS_TOKEN_PREFIX)
    assert created_payload["token_hint"].endswith(created_payload["token"][-4:])

    with patch("app.api.users.SettingsService.get", return_value=True):
        listed = auth_client.get("/api/users/me/opds-tokens")

    assert listed.status_code == 200
    listed_payload = listed.json()
    assert len(listed_payload) == 1
    assert listed_payload[0]["id"] == created_payload["id"]
    assert "token" not in listed_payload[0]

    with patch("app.api.users.SettingsService.get", return_value=True):
        revoked = auth_client.delete(f"/api/users/me/opds-tokens/{created_payload['id']}")

    assert revoked.status_code == 200
    with patch("app.api.users.SettingsService.get", return_value=True):
        assert auth_client.get("/api/users/me/opds-tokens").json() == []


def test_user_opds_token_api_rejects_when_opds_disabled(auth_client):
    with patch("app.api.users.SettingsService.get", return_value=False):
        listed = auth_client.get("/api/users/me/opds-tokens")
        created = auth_client.post("/api/users/me/opds-tokens", json={"name": "Tablet"})
        revoked = auth_client.delete("/api/users/me/opds-tokens/1")

    for response in [listed, created, revoked]:
        assert response.status_code == 503
        assert response.json()["detail"] == "OPDS Support is disabled on this server."


def test_get_and_update_preferences(auth_client):
    initial = auth_client.get("/api/users/me/preferences")
    assert initial.status_code == 200
    assert initial.json()["social_insights_enabled"] is True

    update = auth_client.patch(
        "/api/users/me/preferences",
        json={"social_insights_enabled": False, "monthly_reading_goal": 15},
    )
    assert update.status_code == 200

    after = auth_client.get("/api/users/me/preferences")
    assert after.status_code == 200
    assert after.json() == {
        "social_insights_enabled": False,
        "monthly_reading_goal": 15,
        "appearance": {"theme": None, "accent": None},
    }


def test_update_preferences_rejects_invalid_goal(auth_client):
    response = auth_client.patch("/api/users/me/preferences", json={"monthly_reading_goal": 0})

    assert response.status_code == 422


def test_update_preferences_saves_and_resets_appearance(auth_client, db, normal_user):
    saved = auth_client.patch("/api/users/me/preferences", json={"appearance": {"theme": "noir", "accent": "cyan"}})
    assert saved.status_code == 200
    assert auth_client.get("/api/users/me/preferences").json()["appearance"] == {"theme": "noir", "accent": "cyan"}

    # Other preference changes leave the theme alone.
    auth_client.patch("/api/users/me/preferences", json={"monthly_reading_goal": 12})
    db.refresh(normal_user)
    assert normal_user.appearance == {"theme": "noir", "accent": "cyan"}

    auth_client.patch("/api/users/me/preferences", json={"appearance": {"theme": None, "accent": "violet"}})
    db.refresh(normal_user)
    assert normal_user.appearance == {"accent": "violet"}

    reset = auth_client.patch("/api/users/me/preferences", json={"appearance": None})
    assert reset.status_code == 200
    db.refresh(normal_user)
    assert normal_user.appearance is None


def test_update_preferences_rejects_unknown_theme_or_accent(auth_client):
    theme = auth_client.patch("/api/users/me/preferences", json={"appearance": {"theme": "plaid"}})
    accent = auth_client.patch("/api/users/me/preferences", json={"appearance": {"accent": "plaid"}})

    assert theme.status_code == 422
    assert accent.status_code == 422


def test_update_preferences_refuses_appearance_when_user_themes_are_off(auth_client, db, normal_user):
    db.add(SystemSetting(
        key=setting_keys.FEATURES_USER_THEMES_ENABLED, value="false", category="features", data_type="bool",
    ))
    db.commit()

    response = auth_client.patch("/api/users/me/preferences", json={"appearance": {"theme": "noir"}})

    assert response.status_code == 403
    db.refresh(normal_user)
    assert normal_user.appearance is None


def test_update_password_success_and_incorrect_current(auth_client, db, normal_user):
    bad = auth_client.put(
        "/api/users/me/password",
        json={"current_password": "wrong", "new_password": "newpassword1"},
    )
    assert bad.status_code == 400
    assert bad.json()["detail"] == "Incorrect current password"

    same = auth_client.put(
        "/api/users/me/password",
        json={"current_password": "test1234", "new_password": "test1234"},
    )
    assert same.status_code == 400
    assert same.json()["detail"] == "New password must be different from the current password"

    normal_user.must_change_password = True
    db.commit()

    good = auth_client.put(
        "/api/users/me/password",
        json={"current_password": "test1234", "new_password": "newpassword1"},
    )
    assert good.status_code == 200

    db.refresh(normal_user)
    assert verify_password("newpassword1", normal_user.hashed_password)
    assert normal_user.must_change_password is False


def test_year_in_review_uses_default_and_explicit_year(auth_client):
    class DummyStats:
        def get_year_wrapped(self, year):
            return {"year": year}

    app.dependency_overrides[get_stats_service] = lambda: DummyStats()

    default_response = auth_client.get("/api/users/me/year-in-review")
    explicit_response = auth_client.get("/api/users/me/year-in-review?year=2024")

    assert default_response.status_code == 200
    assert default_response.json()["year"] == datetime.now(timezone.utc).year
    assert explicit_response.status_code == 200
    assert explicit_response.json() == {"year": 2024}


def test_admin_create_user_and_duplicate_username(admin_client, db):
    lib = create_library_with_root(db, "Create User Library", "/tmp/create-user-lib")
    db.commit()

    create_response = admin_client.post(
        "/api/users/",
        json={
            "username": "ReaderOne",
            "email": "reader1@example.com",
            "password": "password123",
            "is_superuser": False,
            "library_ids": [lib.id],
            "max_age_rating": "Teen",
            "allow_unknown_age_ratings": True,
        },
    )

    assert create_response.status_code == 200
    created = create_response.json()
    assert created["username"] == "ReaderOne"
    assert created["must_change_password"] is True
    assert created["accessible_library_ids"] == [lib.id]
    assert created["max_age_rating"] == "Teen"
    assert created["allow_unknown_age_ratings"] is True

    dup_response = admin_client.post(
        "/api/users/",
        json={
            "username": "readerone",
            "email": "reader2@example.com",
            "password": "password123",
            "is_superuser": False,
            "library_ids": [],
        },
    )

    assert dup_response.status_code == 400
    assert dup_response.json()["detail"] == "Username already exists"


def test_admin_create_user_rejects_duplicate_username_with_non_ascii_capital(admin_client):
    payload = {"username": "Élise", "password": "password123", "is_superuser": False, "library_ids": []}

    first = admin_client.post("/api/users/", json={**payload, "email": "elise1@example.com"})
    duplicate = admin_client.post("/api/users/", json={**payload, "email": "elise2@example.com"})

    assert first.status_code == 200
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Username already exists"


def test_admin_create_user_rejects_empty_fields(admin_client):
    response = admin_client.post(
        "/api/users/",
        json={
            "username": "   ",
            "email": "blank@example.com",
            "password": "password123",
            "is_superuser": False,
            "library_ids": [],
        },
    )

    assert response.status_code == 422


def test_admin_list_users_includes_library_ids(admin_client, db):
    lib = create_library_with_root(db, "List User Library", "/tmp/list-user-lib")
    user = User(
        username="list-user",
        email="list-user@example.com",
        hashed_password=get_password_hash("password123"),
        is_superuser=False,
        is_active=True,
        must_change_password=True,
        accessible_libraries=[lib],
    )
    db.add(user)
    db.commit()

    response = admin_client.get("/api/users/?page=1&size=100")

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] >= 1

    listed = next(item for item in payload["items"] if item["username"] == "list-user")
    assert listed["accessible_library_ids"] == [lib.id]
    assert listed["must_change_password"] is True


def test_admin_update_user_handles_normal_and_superuser_modes(admin_client, db):
    lib_a = create_library_with_root(db, "Update Library A", "/tmp/update-lib-a")
    lib_b = create_library_with_root(db, "Update Library B", "/tmp/update-lib-b")
    user = User(
        username="target-user",
        email="target@example.com",
        hashed_password=get_password_hash("password123"),
        is_superuser=False,
        is_active=True,
    )
    db.add(user)
    db.commit()

    missing = admin_client.patch("/api/users/999999", json={"email": "none@example.com"})
    assert missing.status_code == 404

    update_normal = admin_client.patch(
        f"/api/users/{user.id}",
        json={
            "email": "updated@example.com",
            "password": "updatedpass123",
            "is_superuser": False,
            "is_active": False,
            "must_change_password": True,
            "library_ids": [lib_a.id],
            "max_age_rating": "Teen",
            "allow_unknown_age_ratings": True,
        },
    )

    assert update_normal.status_code == 200

    db.refresh(user)
    assert user.email == "updated@example.com"
    assert user.is_active is False
    assert user.is_superuser is False
    assert user.must_change_password is True
    assert verify_password("updatedpass123", user.hashed_password)
    assert [l.id for l in user.accessible_libraries] == [lib_a.id]
    assert user.max_age_rating == "Teen"
    assert user.allow_unknown_age_ratings is True

    update_super = admin_client.patch(
        f"/api/users/{user.id}",
        json={
            "email": "super@example.com",
            "is_superuser": True,
            "must_change_password": False,
            "library_ids": [lib_b.id],
            "max_age_rating": "Mature 17+",
            "allow_unknown_age_ratings": True,
        },
    )

    assert update_super.status_code == 200

    db.refresh(user)
    assert user.is_superuser is True
    assert user.must_change_password is False
    assert user.max_age_rating is None
    assert user.allow_unknown_age_ratings is False
    assert user.accessible_libraries == []


def test_admin_delete_user_guards_and_success(admin_client, admin_user, db):
    target = User(
        username="delete-target",
        email="delete-target@example.com",
        hashed_password=get_password_hash("password123"),
        is_superuser=False,
        is_active=True,
    )
    db.add(target)
    db.commit()

    cannot_self = admin_client.delete(f"/api/users/{admin_user.id}")
    assert cannot_self.status_code == 400
    assert cannot_self.json()["detail"] == "Cannot delete yourself"

    missing = admin_client.delete("/api/users/999999")
    assert missing.status_code == 404

    success = admin_client.delete(f"/api/users/{target.id}")
    assert success.status_code == 200
    assert success.json() == {"message": "User deleted"}

    deleted = db.query(User).filter(User.id == target.id).first()
    assert deleted is None


def test_upload_avatar_validation_and_processing_errors(auth_client, monkeypatch, tmp_path):
    monkeypatch.setattr("app.api.users.settings.avatar_dir", tmp_path / "avatars")

    bad_type = auth_client.post(
        "/api/users/me/avatar",
        files={"file": ("avatar.gif", b"GIF89a", "image/gif")},
    )
    assert bad_type.status_code == 400

    too_large = auth_client.post(
        "/api/users/me/avatar",
        files={"file": ("avatar.png", b"a" * (MAX_AVATAR_SIZE_BYTES + 1), "image/png")},
    )
    assert too_large.status_code == 413

    with patch("app.api.users.ImageService.process_avatar", return_value=False):
        processing_failed = auth_client.post(
            "/api/users/me/avatar",
            files={"file": ("avatar.png", b"small-png", "image/png")},
        )

    assert processing_failed.status_code == 500


def test_upload_avatar_success_and_get_avatar_flows(auth_client, db, normal_user, monkeypatch, tmp_path):
    monkeypatch.setattr("app.api.users.settings.avatar_dir", tmp_path / "avatars")

    def fake_process_avatar(content, file_path):
        Path(file_path).write_bytes(content)
        return True

    with patch("app.api.users.ImageService.process_avatar", side_effect=fake_process_avatar):
        upload = auth_client.post(
            "/api/users/me/avatar",
            files={"file": ("avatar.png", b"avatar-bytes", "image/png")},
        )

    assert upload.status_code == 200
    assert upload.json()["url"] == f"/api/users/{normal_user.id}/avatar"

    db.refresh(normal_user)
    get_ok = auth_client.get(f"/api/users/{normal_user.id}/avatar")
    assert get_ok.status_code == 200
    # The avatar response must not keep the request's pool connection open
    assert not db.in_transaction()

    Path(normal_user.avatar_path).unlink(missing_ok=True)

    missing_file = auth_client.get(f"/api/users/{normal_user.id}/avatar")
    assert missing_file.status_code == 404
    assert missing_file.json()["detail"] == "Avatar file missing"


def test_get_avatar_not_found_when_user_or_avatar_missing(client, db, normal_user):
    not_found = client.get("/api/users/999999/avatar")
    assert not_found.status_code == 404

    normal_user.avatar_path = None
    db.commit()

    missing_avatar = client.get(f"/api/users/{normal_user.id}/avatar")
    assert missing_avatar.status_code == 404
    assert missing_avatar.json()["detail"] == "Avatar not found"


def test_user_routes_are_sync_so_they_run_in_the_threadpool():
    # An async route would run its blocking queries on the event loop and stall
    # the whole worker. upload_avatar awaits the upload and is reworked separately.
    import inspect
    from app.api.users import router

    async_routes = [route.name for route in router.routes if inspect.iscoroutinefunction(route.endpoint)]
    assert async_routes == ["upload_avatar"]


def test_admin_list_users_shows_active_lockouts(admin_client, db):
    locked = User(
        username="locked-user",
        email="locked@example.com",
        hashed_password=get_password_hash("password123"),
        locked_until=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    expired = User(
        username="expired-lock-user",
        email="expired-lock@example.com",
        hashed_password=get_password_hash("password123"),
        locked_until=datetime.now(timezone.utc) - timedelta(minutes=10),
    )
    db.add_all([locked, expired])
    db.commit()

    items = {item["username"]: item for item in admin_client.get("/api/users/").json()["items"]}

    assert items["locked-user"]["locked_until"] is not None
    assert items["expired-lock-user"]["locked_until"] is None


def test_admin_unlock_user_clears_lockout(admin_client, db):
    user = User(
        username="unlock-me",
        email="unlock-me@example.com",
        hashed_password=get_password_hash("password123"),
        failed_login_count=2,
        locked_until=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    db.add(user)
    db.commit()

    response = admin_client.post(f"/api/users/{user.id}/unlock")

    assert response.status_code == 200
    db.refresh(user)
    assert user.locked_until is None
    assert user.failed_login_count == 0
    assert admin_client.post("/api/users/999999/unlock").status_code == 404


def test_unlock_user_requires_admin(auth_client, normal_user):
    response = auth_client.post(f"/api/users/{normal_user.id}/unlock")

    assert response.status_code == 400


def test_admin_cannot_deactivate_themselves(admin_client, db, admin_user):
    response = admin_client.patch(
        f"/api/users/{admin_user.id}",
        json={"email": admin_user.email, "is_active": False},
    )

    assert response.status_code == 400
    db.refresh(admin_user)
    assert admin_user.is_active is True


def test_admin_cannot_remove_their_own_admin_role(admin_client, db, admin_user):
    response = admin_client.patch(
        f"/api/users/{admin_user.id}",
        json={"email": admin_user.email, "is_superuser": False},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Cannot remove your own admin role"
    db.refresh(admin_user)
    assert admin_user.is_superuser is True


def test_admin_can_remove_another_admins_role(admin_client, db, normal_user):
    normal_user.is_superuser = True
    db.commit()

    response = admin_client.patch(
        f"/api/users/{normal_user.id}",
        json={"email": normal_user.email, "is_superuser": False},
    )

    assert response.status_code == 200
    db.refresh(normal_user)
    assert normal_user.is_superuser is False
