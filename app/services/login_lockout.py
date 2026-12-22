"""
Locks an account for a while after too many wrong passwords in a row.

Sign-in failures look the same whether the username is unknown, the password
is wrong, or the account is locked, so the response never tells anyone that an
account exists or is locked. A lockout only stops new password sign-ins:
sessions that are already signed in keep working.

An admin who is locked out with nobody to unlock them can do it on the server:
    python -m app.services.login_lockout --unlock <username>
"""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy.orm import Session

from app.core import setting_keys
from app.core.security import get_password_hash, verify_password
from app.database import SessionLocal
from app.models.user import User
from app.services.settings_service import SettingsService

LOGIN_FAILED_DETAIL = "Incorrect username or password"


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _lockout_settings(db: Session) -> tuple[int, int]:
    """The number of failures that locks an account (0 means never) and the lockout length in minutes."""
    settings_service = SettingsService(db)
    attempts = settings_service.get(setting_keys.SECURITY_LOGIN_LOCKOUT_ATTEMPTS) or 0
    minutes = settings_service.get(setting_keys.SECURITY_LOGIN_LOCKOUT_MINUTES) or 1
    return attempts, minutes


def login_failed_detail(db: Session) -> str:
    """The message for every failed sign-in, the same for every account."""
    attempts, minutes = _lockout_settings(db)
    if attempts <= 0:
        return LOGIN_FAILED_DETAIL
    return (
        f"{LOGIN_FAILED_DETAIL}. Too many failed attempts pause sign-in "
        f"for {minutes} minute{'' if minutes == 1 else 's'}."
    )


def is_locked(user: User, now: datetime | None = None) -> bool:
    locked_until = _as_utc(user.locked_until)
    if locked_until is None:
        return False
    return locked_until > (now or datetime.now(timezone.utc))


def active_lock_until(user: User) -> datetime | None:
    """When the user's lockout ends, or None if they are not locked."""
    return _as_utc(user.locked_until) if is_locked(user) else None


def record_failed_login(db: Session, user: User) -> None:
    """Count a wrong password, and lock the account once the limit is reached."""
    attempts, minutes = _lockout_settings(db)
    if attempts <= 0 or is_locked(user):
        return

    # Increment in SQL so parallel OPDS requests each count.
    db.query(User).filter(User.id == user.id).update(
        {User.failed_login_count: User.failed_login_count + 1},
        synchronize_session=False,
    )
    db.commit()
    db.refresh(user)

    if user.failed_login_count >= attempts:
        user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        user.failed_login_count = 0
        db.commit()


def clear_failed_logins(db: Session, user: User) -> None:
    """Forget wrong passwords after a successful sign-in or an admin unlock."""
    if not user.failed_login_count and user.locked_until is None:
        return
    user.failed_login_count = 0
    user.locked_until = None
    db.commit()


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    return get_password_hash("parker-unknown-user")


def verify_password_for_unknown_user(password: str) -> None:
    """Check a password against a throwaway hash so unknown usernames take as long as known ones."""
    verify_password(password, _dummy_password_hash())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Unlock an account locked by too many wrong passwords.")
    parser.add_argument("--unlock", metavar="USERNAME", required=True, help="The account to unlock")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        user = db.query(User).filter(User.username == args.unlock).first()
        if not user:
            sys.exit(f"No user named {args.unlock!r}. Usernames are case-sensitive.")

        was_locked = is_locked(user)
        clear_failed_logins(db, user)
        print(f"Unlocked {user.username}." if was_locked else f"{user.username} was not locked.")
        if not user.is_active:
            print("This account is deactivated, so it still can't sign in.")


if __name__ == "__main__":
    main()
