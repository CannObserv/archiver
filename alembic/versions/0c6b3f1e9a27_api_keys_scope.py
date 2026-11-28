"""api_keys.scope: what an API key may call

Revision ID: 0c6b3f1e9a27
Revises: 165ea64cebdc
Create Date: 2026-11-28 23:30:00.000000

archiver#381: every ``/api/v1`` route declares a scope, ``read`` < ``create`` <
``admin``, and a key reaches the routes at its scope and below
(``docs/API_KEYS.md``).

- ``scope varchar(16) NOT NULL DEFAULT 'read'``: every existing key reads
  ``read`` (production's one key, ``co_1afb8``, included: the operator's D2).
  On Postgres 16 a constant default is a catalog change, not a table rewrite.
- ``ck_api_keys_scope``: exactly ``src.core.key_scope.KEY_SCOPES``
  (``tests/core/models/test_api_key.py`` pins the parity).

**Expand-only** (archiver#330 D3): the column is server-defaulted, so the
previous release's ORM, which doesn't name it, still mints, and mints ``read``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0c6b3f1e9a27"
down_revision: str | Sequence[str] | None = "165ea64cebdc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the column, defaulted to ``read``, and its vocabulary CHECK."""
    op.add_column(
        "api_keys",
        sa.Column("scope", sa.String(length=16), server_default="read", nullable=False),
        schema="information",
    )
    op.create_check_constraint(
        "ck_api_keys_scope",
        "api_keys",
        "scope IN ('read', 'create', 'admin')",
        schema="information",
    )


def downgrade() -> None:
    """Reverse. Every key goes back to reaching every route."""
    op.drop_constraint("ck_api_keys_scope", "api_keys", type_="check", schema="information")
    op.drop_column("api_keys", "scope", schema="information")
