"""replication_commands.trigger + requested_by: what started an occasion, and who clicked

Revision ID: bf445569c2c5
Revises: 382842b2f8d9
Create Date: 2026-12-13 12:00:00.000000

archiver#653. An automatic occasion (``issue_for_revision``) and an operator's
**Replicate now** (``issue_for_assignment``) wrote identical rows; the only
trace of a manual run was a journal line.

- ``trigger``: nullable ``VARCHAR(20)``, ``ck_replication_commands_trigger``
  holding ``'revision'`` / ``'manual'``. NULL = unknown: every row written
  before this migration, deliberately **not** back-filled.
- ``requested_by``: nullable ULID, FK to ``app_users.id`` ``ON DELETE SET
  NULL`` (``capture_commands``' shape). Set on manual rows only.

**Expand-only** (archiver#330 D3): the previous release's ORM never names
either column, and a NULL passes the CHECK.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bf445569c2c5"
down_revision: str | Sequence[str] | None = "382842b2f8d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "replication_commands"
_CHECK = "ck_replication_commands_trigger"
_FK = "fk_replication_commands_requested_by"


def upgrade() -> None:
    """Add both columns, the vocabulary check and the user FK. No back-fill."""
    op.add_column(
        _TABLE, sa.Column("trigger", sa.String(length=20), nullable=True), schema="information"
    )
    op.add_column(
        _TABLE, sa.Column("requested_by", sa.String(length=26), nullable=True), schema="information"
    )
    op.create_check_constraint(
        _CHECK, _TABLE, "trigger IN ('revision', 'manual')", schema="information"
    )
    op.create_foreign_key(
        _FK,
        _TABLE,
        "app_users",
        ["requested_by"],
        ["id"],
        source_schema="information",
        referent_schema="information",
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drop both columns. Destroys every recorded trigger and operator."""
    op.drop_constraint(_FK, _TABLE, schema="information", type_="foreignkey")
    op.drop_constraint(_CHECK, _TABLE, schema="information", type_="check")
    op.drop_column(_TABLE, "requested_by", schema="information")
    op.drop_column(_TABLE, "trigger", schema="information")
