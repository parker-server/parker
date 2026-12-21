import logging
from datetime import datetime, timezone, timedelta
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from jose import jwt, JWTError

from app.api.deps import SessionDep, CurrentUser
from app.core.security import create_access_token, get_password_hash, verify_password, create_refresh_token
from app.models.user import User
from app.config import settings
from app.services.login_lockout import (
    is_locked,
    login_failed_detail,
    record_failed_login,
    verify_password_for_unknown_user,
)

router = APIRouter()
logger = logging.getLogger("app.auth")


# Schema for Registration
class UserCreate(BaseModel):
    username: str
    password: str
    email: str


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    lifetime_in_seconds: int
    must_change_password: bool = False


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    is_superuser: bool
    must_change_password: bool

class RefreshRequest(BaseModel):
    refresh_token: str

@router.post("/token", response_model=AuthTokenResponse, name="login_for_access_token")
async def login_for_access_token(
        form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
        db: SessionDep,
        request: Request,
):
    """
    OAuth2 compatible token login, get an access token for future requests
    """
    user = db.query(User).filter(User.username == form_data.username).first()

    # Every failure gets the same message, so it never reveals whether the
    # account exists, is locked, or is disabled.
    reason = None
    if not user:
        verify_password_for_unknown_user(form_data.password)
        reason = "unknown_user"
    elif not verify_password(form_data.password, user.hashed_password):
        record_failed_login(db, user)
        reason = "invalid_password"
    elif is_locked(user):
        reason = "locked"
    elif not user.is_active:
        reason = "inactive"

    if reason:
        logger.warning(
            "Authentication failed via password login: username=%r ip=%s path=%s reason=%s",
            form_data.username,
            request.client.host if request.client else "unknown",
            request.url.path,
            reason,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=login_failed_detail(db),
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Update Last Login, and forget earlier wrong passwords
    user.last_login = datetime.now(timezone.utc)
    user.failed_login_count = 0
    user.locked_until = None
    db.commit()

    # 1. Create Short-Lived Access Token (e.g. 30 mins)
    access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
    access_token = create_access_token(
        subject=user.username, expires_delta=access_token_expires
    )

    # 2. Create Long-Lived Refresh Token (e.g. 7 days)
    refresh_token = create_refresh_token(subject=user.username)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "lifetime_in_seconds": (settings.access_token_expire_minutes * 60),
        "must_change_password": user.must_change_password,
    }


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh_access_token(req: RefreshRequest, db: SessionDep):
    """
    Use a valid Refresh Token to get a new Access Token.
    This implements 'Sliding Expiration'.
    """
    try:
        # Decode and validate
        payload = jwt.decode(req.refresh_token, settings.secret_key, algorithms=[settings.algorithm])
        username: str = payload.get("sub")
        token_type: str = payload.get("type")

        if username is None or token_type != "refresh":
            raise HTTPException(status_code=401, detail="Invalid refresh token")

        # Check if user still exists/is active
        user = db.query(User).filter(User.username == username).first()
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if not user.is_active:
            raise HTTPException(status_code=401, detail="Account disabled")

        # Success! Issue NEW Access Token
        access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
        access_token = create_access_token(
            subject=user.username, expires_delta=access_token_expires
        )

        # Rotate Refresh Token (Security Best Practice)
        # We issue a new refresh token so the old one can't be reused forever if stolen.
        new_refresh_token = create_refresh_token(subject=user.username)

        return {
            "access_token": access_token,
            "refresh_token": new_refresh_token,
            "token_type": "bearer",
            "lifetime_in_seconds": (settings.access_token_expire_minutes * 60),
            "must_change_password": user.must_change_password,
        }

    except JWTError:
        raise HTTPException(status_code=401, detail="Could not validate credentials")

@router.get("/me", response_model=UserResponse, name="read_users_me")
async def read_users_me(current_user: CurrentUser):
    """
    Get current user details
    """
    return {
        "id": current_user.id,
        "username": current_user.username,
        "email": current_user.email,
        "is_superuser": current_user.is_superuser,
        "must_change_password": current_user.must_change_password,
    }
