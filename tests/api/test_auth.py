import logging
from datetime import datetime, timedelta, timezone

from app.core import setting_keys
from app.services.settings_service import SettingsService

from app.core.security import create_access_token, create_refresh_token


def _use_test_db_for_password_change_middleware(monkeypatch, db):
    class SessionProxy:
        def __init__(self, session):
            self.session = session

        def query(self, *args, **kwargs):
            return self.session.query(*args, **kwargs)

        def close(self):
            pass

    monkeypatch.setattr("app.main.SessionLocal", lambda: SessionProxy(db))


def test_login_for_access_token_success_updates_last_login(client, db, normal_user):
    response = client.post(
        "/api/auth/token",
        data={"username": normal_user.username, "password": "test1234"},
    )

    assert response.status_code == 200
    payload = response.json()

    assert payload["token_type"] == "bearer"
    assert payload["access_token"]
    assert payload["refresh_token"]
    assert payload["lifetime_in_seconds"] > 0
    assert payload["must_change_password"] is False

    db.refresh(normal_user)
    assert normal_user.last_login is not None


def test_login_for_access_token_reports_required_password_change(client, db, normal_user):
    normal_user.must_change_password = True
    db.commit()

    response = client.post(
        "/api/auth/token",
        data={"username": normal_user.username, "password": "test1234"},
    )

    assert response.status_code == 200
    assert response.json()["must_change_password"] is True


def test_login_for_access_token_rejects_invalid_credentials(client, normal_user):
    response = client.post(
        "/api/auth/token",
        data={"username": normal_user.username, "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password"


def test_login_for_access_token_logs_invalid_password(client, normal_user, caplog):
    caplog.set_level(logging.WARNING, logger="app.auth")

    response = client.post(
        "/api/auth/token",
        data={"username": normal_user.username, "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert any(
        "Authentication failed via password login" in record.message
        and "reason=invalid_password" in record.message
        and f"username='{normal_user.username}'" in record.message
        for record in caplog.records
    )


def test_login_for_access_token_logs_unknown_user(client, caplog):
    caplog.set_level(logging.WARNING, logger="app.auth")

    response = client.post(
        "/api/auth/token",
        data={"username": "missing-user", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert any(
        "Authentication failed via password login" in record.message
        and "reason=unknown_user" in record.message
        and "username='missing-user'" in record.message
        for record in caplog.records
    )


def test_refresh_access_token_success(client, normal_user):
    refresh_token = create_refresh_token(subject=normal_user.username)

    response = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})

    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["access_token"]
    assert payload["refresh_token"]
    assert payload["must_change_password"] is False


def test_refresh_access_token_rejects_non_refresh_token(client, normal_user):
    access_token = create_access_token(subject=normal_user.username)

    response = client.post("/api/auth/refresh", json={"refresh_token": access_token})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid refresh token"


def test_refresh_access_token_rejects_invalid_token(client):
    response = client.post("/api/auth/refresh", json={"refresh_token": "not-a-real-token"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Could not validate credentials"


def test_read_users_me(auth_client, normal_user):
    response = auth_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": normal_user.id,
        "username": normal_user.username,
        "email": normal_user.email,
        "is_superuser": False,
        "must_change_password": False,
    }


def test_required_password_change_redirects_html_navigation(client, db, normal_user, monkeypatch):
    _use_test_db_for_password_change_middleware(monkeypatch, db)
    normal_user.must_change_password = True
    db.commit()
    token = create_access_token(subject=normal_user.username)
    client.cookies.set("access_token", token)

    response = client.get(
        "/user/dashboard",
        headers={"accept": "text/html"},
        follow_redirects=False,
    )

    assert response.status_code == 307
    assert response.headers["location"] == "/user/change-password?next=/user/dashboard"


def test_required_password_change_blocks_regular_api_calls(client, db, normal_user, monkeypatch):
    _use_test_db_for_password_change_middleware(monkeypatch, db)
    normal_user.must_change_password = True
    db.commit()
    token = create_access_token(subject=normal_user.username)

    response = client.get(
        "/api/users/me/preferences",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Password change required"


def test_required_password_change_lookup_runs_off_the_event_loop(client, normal_user, monkeypatch):
    import asyncio

    calls = []

    def fake_lookup(username):
        try:
            asyncio.get_running_loop()
            calls.append((username, "event loop"))
        except RuntimeError:
            calls.append((username, "threadpool"))
        return False

    monkeypatch.setattr("app.main._user_must_change_password", fake_lookup)
    token = create_access_token(subject=normal_user.username)

    client.get("/api/users/me/preferences", headers={"Authorization": f"Bearer {token}"})

    assert calls == [(normal_user.username, "threadpool")]


def _count_password_change_lookups(monkeypatch, must_change: bool) -> list[str]:
    calls = []

    def fake_lookup(username):
        calls.append(username)
        return must_change

    monkeypatch.setattr("app.main._user_must_change_password", fake_lookup)
    return calls


def test_required_password_change_check_remembers_users_who_dont_need_it(client, normal_user, monkeypatch):
    calls = _count_password_change_lookups(monkeypatch, must_change=False)
    headers = {"Authorization": f"Bearer {create_access_token(subject=normal_user.username)}"}

    for _ in range(3):
        assert client.get("/api/users/me/preferences", headers=headers).status_code != 403

    assert calls == [normal_user.username]


def test_required_password_change_check_always_rechecks_users_who_must_change(client, normal_user, monkeypatch):
    # Caching "must change" would keep redirecting a user after they changed it
    calls = _count_password_change_lookups(monkeypatch, must_change=True)
    headers = {"Authorization": f"Bearer {create_access_token(subject=normal_user.username)}"}

    for _ in range(2):
        assert client.get("/api/users/me/preferences", headers=headers).status_code == 403

    assert calls == [normal_user.username, normal_user.username]


def test_required_password_change_check_rechecks_after_cache_expires(client, normal_user, monkeypatch):
    monkeypatch.setattr("app.core.security.PASSWORD_CHANGE_CACHE_SECONDS", 0)
    calls = _count_password_change_lookups(monkeypatch, must_change=False)
    headers = {"Authorization": f"Bearer {create_access_token(subject=normal_user.username)}"}

    client.get("/api/users/me/preferences", headers=headers)
    client.get("/api/users/me/preferences", headers=headers)

    assert calls == [normal_user.username, normal_user.username]


def test_admin_forcing_password_change_applies_at_once_in_the_same_worker(
        admin_client, db, normal_user, monkeypatch
):
    _use_test_db_for_password_change_middleware(monkeypatch, db)
    user_headers = {"Authorization": f"Bearer {create_access_token(subject=normal_user.username)}"}
    assert admin_client.get("/api/users/me/preferences", headers=user_headers).status_code == 200

    response = admin_client.patch(
        f"/api/users/{normal_user.id}",
        json={"email": normal_user.email, "must_change_password": True},
    )
    assert response.status_code == 200

    blocked = admin_client.get("/api/users/me/preferences", headers=user_headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "Password change required"


def test_required_password_change_page_and_password_update_are_allowed(client, db, normal_user, monkeypatch):
    _use_test_db_for_password_change_middleware(monkeypatch, db)
    normal_user.must_change_password = True
    db.commit()
    token = create_access_token(subject=normal_user.username)
    client.cookies.set("access_token", token)

    page = client.get("/user/change-password")
    assert page.status_code == 200
    assert "Set your own password before continuing." in page.text

    update = client.put(
        "/api/users/me/password",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_password": "test1234", "new_password": "newpassword1"},
    )

    assert update.status_code == 200
    db.refresh(normal_user)
    assert normal_user.must_change_password is False

    preferences = client.get(
        "/api/users/me/preferences",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert preferences.status_code == 200


def _set_lockout(db, attempts: int, minutes: int = 15) -> None:
    settings_service = SettingsService(db)
    settings_service.initialize_defaults()
    settings_service.update(setting_keys.SECURITY_LOGIN_LOCKOUT_ATTEMPTS, attempts)
    settings_service.update(setting_keys.SECURITY_LOGIN_LOCKOUT_MINUTES, minutes)


def _login(client, username: str, password: str):
    return client.post("/api/auth/token", data={"username": username, "password": password})


def test_login_locks_account_after_too_many_wrong_passwords(client, db, normal_user):
    _set_lockout(db, attempts=3, minutes=10)

    for _ in range(3):
        failed = _login(client, normal_user.username, "wrong-password")
        assert failed.status_code == 401

    db.refresh(normal_user)
    assert normal_user.locked_until is not None
    assert normal_user.failed_login_count == 0

    # The right password is refused while locked, with the same message.
    locked = _login(client, normal_user.username, "test1234")
    assert locked.status_code == 401
    assert locked.json()["detail"] == failed.json()["detail"]


def test_login_failure_message_is_the_same_for_every_account(client, db, normal_user):
    _set_lockout(db, attempts=5, minutes=15)

    unknown = _login(client, "nobody-here", "whatever")
    wrong = _login(client, normal_user.username, "wrong-password")

    expected = "Incorrect username or password. Too many failed attempts pause sign-in for 15 minutes."
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"] == expected


def test_login_lockout_ends_after_its_time(client, db, normal_user):
    _set_lockout(db, attempts=3)
    normal_user.locked_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    normal_user.failed_login_count = 2
    db.commit()

    response = _login(client, normal_user.username, "test1234")

    assert response.status_code == 200
    db.refresh(normal_user)
    assert normal_user.locked_until is None
    assert normal_user.failed_login_count == 0


def test_successful_login_resets_wrong_password_count(client, db, normal_user):
    _set_lockout(db, attempts=3)

    _login(client, normal_user.username, "wrong-password")
    _login(client, normal_user.username, "wrong-password")
    assert _login(client, normal_user.username, "test1234").status_code == 200

    db.refresh(normal_user)
    assert normal_user.failed_login_count == 0
    assert _login(client, normal_user.username, "wrong-password").status_code == 401
    db.refresh(normal_user)
    assert normal_user.locked_until is None


def test_login_lockout_off_when_attempts_is_zero(client, db, normal_user):
    _set_lockout(db, attempts=0)

    for _ in range(10):
        response = _login(client, normal_user.username, "wrong-password")
    assert response.json()["detail"] == "Incorrect username or password"

    db.refresh(normal_user)
    assert normal_user.locked_until is None
    assert _login(client, normal_user.username, "test1234").status_code == 200


def test_login_refuses_inactive_user_with_the_usual_message(client, db, normal_user):
    normal_user.is_active = False
    db.commit()

    response = _login(client, normal_user.username, "test1234")

    assert response.status_code == 401
    assert response.json()["detail"].startswith("Incorrect username or password")


def test_refresh_access_token_rejects_inactive_user(client, db, normal_user):
    refresh_token = create_refresh_token(subject=normal_user.username)
    normal_user.is_active = False
    db.commit()

    response = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})

    assert response.status_code == 401


def test_refresh_access_token_still_works_while_locked(client, db, normal_user):
    refresh_token = create_refresh_token(subject=normal_user.username)
    normal_user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()

    response = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})

    assert response.status_code == 200
