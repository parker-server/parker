from sqlalchemy import Boolean, Column, Integer, String, DateTime, ForeignKey, JSON, Table
from sqlalchemy.orm import relationship
from datetime import datetime, timezone
from app.database import Base

# Many to many Junction Table
user_libraries = Table(
    'user_libraries',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id', ondelete="CASCADE"), primary_key=True),
    Column('library_id', Integer, ForeignKey('libraries.id', ondelete="CASCADE"), primary_key=True)
)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    avatar_path = Column(String, nullable=True)
    social_insights_enabled = Column("share_progress_enabled", Boolean, default=True, nullable=False)

    max_age_rating = Column(String, nullable=True, default=None)
    allow_unknown_age_ratings = Column(Boolean, default=False, nullable=False)
    monthly_reading_goal = Column(Integer, default=10, nullable=False)
    home_rail_layout = Column(JSON, nullable=True)
    # Keyed by notification kind, then channel: {"follow_arrivals": {"in_app": false}}.
    # Missing keys mean the kind's default.
    notification_preferences = Column(JSON, nullable=True)
    # The user's site theme: {"theme": "noir", "accent": "cyan"}.
    # Missing keys mean the server default (see app/core/themes.py).
    appearance = Column(JSON, nullable=True)


    # Permissions
    is_active = Column(Boolean, default=True)
    is_superuser = Column(Boolean, default=False)
    can_download = Column(Boolean, default=True, nullable=False)
    can_report = Column(Boolean, default=True, nullable=False)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_login = Column(DateTime, nullable=True)

    # Sign-in lockout: wrong passwords in a row, and when a lockout ends.
    failed_login_count = Column(Integer, default=0, nullable=False, server_default="0")
    locked_until = Column(DateTime, nullable=True)

    #======================
    # Relationships
    #======================

    # When a user is deleted, delete their reading history too
    reading_progress = relationship("ReadingProgress", back_populates="user", cascade="all, delete-orphan")
    bookmarks = relationship("Bookmark", back_populates="user", cascade="all, delete-orphan")

    # Many-to-Many Relationship
    # We use a string "Library" to avoid circular imports if Library imports User
    accessible_libraries = relationship("Library", secondary=user_libraries, backref="allowed_users")

    # Pull Lists Relationship. use the string "PullList" to avoid circular imports.
    pull_lists = relationship("PullList", back_populates="user", cascade="all, delete-orphan")

    # Saved cover mural layouts owned by the user.
    cover_murals = relationship("CoverMural", back_populates="user", cascade="all, delete-orphan")

    # Revocable OPDS keys owned by the user.
    opds_tokens = relationship("UserOPDSToken", back_populates="user", cascade="all, delete-orphan")

    # In-app notifications for the user.
    notifications = relationship("Notification", cascade="all, delete-orphan")

    # Problem reports the user made, and ones they resolved as an admin. Both are kept
    # when the user is deleted, with user_id or resolved_by_id cleared.
    problem_reports = relationship(
        "ProblemReport",
        foreign_keys="ProblemReport.user_id",
        back_populates="user",
    )
    resolved_problem_reports = relationship(
        "ProblemReport",
        foreign_keys="ProblemReport.resolved_by_id",
        back_populates="resolved_by",
    )

    # Use cascade="all, delete-orphan" so that if a user is deleted, their logs are wiped too
    activity_logs = relationship("ActivityLog", back_populates="user", cascade="all, delete-orphan")
