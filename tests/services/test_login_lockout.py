from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest

from app.services import login_lockout


@pytest.fixture(autouse=True)
def _use_test_db(monkeypatch, db):
    monkeypatch.setattr(login_lockout, "SessionLocal", lambda: nullcontext(db))


def test_unlock_command_clears_an_admin_lockout(db, admin_user, capsys):
    admin_user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()

    login_lockout.main(["--unlock", admin_user.username])

    db.refresh(admin_user)
    assert admin_user.locked_until is None
    assert admin_user.failed_login_count == 0
    assert capsys.readouterr().out == "Unlocked admin.\n"


def test_unlock_command_says_when_the_account_was_not_locked(admin_user, capsys):
    login_lockout.main(["--unlock", admin_user.username])

    assert capsys.readouterr().out == "admin was not locked.\n"


def test_unlock_command_does_not_reactivate_an_account(db, normal_user, capsys):
    normal_user.is_active = False
    normal_user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()

    login_lockout.main(["--unlock", normal_user.username])

    db.refresh(normal_user)
    assert normal_user.is_active is False
    assert "still can't sign in" in capsys.readouterr().out


def test_unlock_command_fails_for_an_unknown_user(admin_user):
    with pytest.raises(SystemExit) as exc:
        login_lockout.main(["--unlock", "nobody-here"])

    assert "No user named 'nobody-here'" in str(exc.value)
