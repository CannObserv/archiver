"""API key — per-user hashed key for authenticating /api/v1/* requests."""

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.key_scope import DEFAULT_KEY_SCOPE
from src.core.models.base import Base, ULIDType, generate_ulid


class ApiKey(Base):
    """A per-user hashed API key. Raw key is shown once at creation and never stored."""

    __tablename__ = "api_keys"

    id: Mapped[ULID] = mapped_column(ULIDType(), primary_key=True, default=generate_ulid)
    user_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.app_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(Text(), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(8), nullable=False)
    key_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DEFAULT_KEY_SCOPE, server_default=DEFAULT_KEY_SCOPE
    )
    """``read``, ``create`` or ``admin`` (archiver#381, ``src.core.key_scope``): the
    highest class of ``/api/v1`` route this key may call. Fixed at minting: a
    different scope is a new key, never an edit of this one."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        CheckConstraint("scope IN ('read', 'create', 'admin')", name="ck_api_keys_scope"),
        {"schema": "information"},
    )
