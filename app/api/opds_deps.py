import logging
from typing import Annotated
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.api.deps import SessionDep
from app.core import setting_keys
from app.models.user import User
from app.core.security import verify_password
from app.services.login_lockout import (
    LOGIN_FAILED_DETAIL,
    clear_failed_logins,
    is_locked,
    record_failed_login,
    verify_password_for_unknown_user,
)
from app.services.opds_tokens import authenticate_opds_token, mark_opds_token_used
from app.services.settings_service import SettingsService

OPDS_AUTH_CHALLENGE = 'Basic realm="Parker OPDS"'
security = HTTPBasic(realm="Parker OPDS")
logger = logging.getLogger("app.auth")

def get_current_user_opds(
        credentials: Annotated[HTTPBasicCredentials, Depends(security)],
        db: SessionDep,
        request: Request,
) -> User:
    """
    Validates Basic Auth credentials for OPDS clients.
    Also checks if OPDS is globally enabled.
    """
    # 1. Check Global Setting
    settings_service = SettingsService(db)
    if not settings_service.get(setting_keys.SERVER_OPDS_ENABLED):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OPDS Support is disabled on this server."
        )

    # 2. Check User
    user = db.query(User).filter(User.username == credentials.username).first()

    # 3. Verify a revocable OPDS key or the account password. Every failure
    # gets the same response. A lockout stops the password but not OPDS keys,
    # which can't be guessed.
    opds_token = None
    password_valid = False
    reason = None
    if not user:
        verify_password_for_unknown_user(credentials.password)
        reason = "unknown_user"
    else:
        opds_token = authenticate_opds_token(db, user, credentials.password)
        if not opds_token:
            password_valid = verify_password(credentials.password, str(user.hashed_password))

        if not password_valid and not opds_token:
            record_failed_login(db, user)
            reason = "invalid_password"
        elif password_valid and is_locked(user):
            reason = "locked"
        elif not user.is_active:
            reason = "inactive"

    if reason:
        logger.warning(
            "Authentication failed via OPDS basic auth: username=%r ip=%s path=%s reason=%s",
            credentials.username,
            request.client.host if request.client else "unknown",
            request.url.path,
            reason,
        )
        # OPDS clients need standard 401 to prompt for password
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=LOGIN_FAILED_DETAIL,
            headers={"WWW-Authenticate": OPDS_AUTH_CHALLENGE},
        )

    if password_valid:
        clear_failed_logins(db, user)

    if user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required",
        )

    if opds_token:
        mark_opds_token_used(db, opds_token)

    return user


# Dependency Alias
OPDSUser = Annotated[User, Depends(get_current_user_opds)]
