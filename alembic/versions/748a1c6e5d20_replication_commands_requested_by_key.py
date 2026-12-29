"""replication_commands.requested_by_key: the API key that asked for a copy

Revision ID: 748a1c6e5d20
Revises: 709c4e8a1d36
Create Date: 2026-12-29 18:00:00.000000

archiver#748. The API can now ask for a copy of an item's current version, as the
dashboard's **Replicate now** does. Both write ``trigger='manual'``, and
``requested_by`` is the operator, or the key's owner. This column holds the key.

- Nullable ULID, FK to ``api_keys.id`` ``ON DELETE SET NULL``
  (``fetch_discontinuities.changed_by_key``'s shape). NULL on a dashboard click,
  on an automatic occasion, and on every row written before this. No back-fill.

**Expand-only** (archiver#330 D3): the previous release's ORM never names it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "748a1c6e5d20"
down_revision: str | Sequence[str] | None = "709c4e8a1d36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "replication_commands"
_FK = "fk_replication_commands_requested_by_key"


def upgrade() -> None:
    """Add the column and its key FK. No back-fill."""
    op.add_column(
        _TABLE,
        sa.Column("requested_by_key", sa.String(length=26), nullable=True),
        schema="information",
    )
    op.create_foreign_key(
        _FK,
        _TABLE,
        "api_keys",
        ["requested_by_key"],
        ["id"],
        source_schema="information",
        referent_schema="information",
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop the column. Destroys the record of which key asked."""
    op.drop_constraint(_FK, _TABLE, schema="information", type_="foreignkey")
    op.drop_column(_TABLE, "requested_by_key", schema="information")
