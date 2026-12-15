"""identifier types and info item identifiers

Revision ID: d3a7c1e5b9f2
Revises: bf445569c2c5
Create Date: 2026-12-15 16:00:00.000000

archiver#661: Power Map's identifier pattern, ported. ``identifier_types`` is
the catalog; ``info_item_identifiers`` holds any number of (type, value) pairs
per item. The type's two "one-…" flags are copied onto each row, pinned by a
composite FK, so two partial unique indexes enforce them
(``src/core/models/identifier.py``).

Seeds ``co_ulid``: the WordPress post ``ulid``, one item per value, one value
per item, immutable, 26 uppercase Crockford base32 characters (the rule
WordPress itself enforces, cannabis.observer-wordpress#1311).

**Expand-only** (archiver#330 D3): two new tables the previous release's ORM
never names. Nothing announces identifiers, so the deploy emits nothing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3a7c1e5b9f2"
down_revision: str | Sequence[str] | None = "bf445569c2c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "information"

#: The seed's id is fixed so every database names ``co_ulid`` alike.
CO_ULID_TYPE_ID = "01M9X3HNHH5B80GVKBZ9HXDW8W"
CO_ULID_PATTERN = "^[0-9A-HJKMNP-TV-Z]{26}$"


def upgrade() -> None:
    """Create both tables and seed ``co_ulid``."""
    op.create_table(
        "identifier_types",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), server_default="info_item", nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("one_item_per_value", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("one_value_per_item", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("immutable", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("value_pattern", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("slug ~ '^[a-z][a-z0-9_]*$'", name="ck_identifier_types_slug"),
        sa.CheckConstraint("entity_type IN ('info_item')", name="ck_identifier_types_entity_type"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
        sa.UniqueConstraint(
            "id", "one_item_per_value", "one_value_per_item", name="uq_identifier_types_id_flags"
        ),
        schema=_SCHEMA,
    )
    op.create_table(
        "info_item_identifiers",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("info_item_id", sa.String(length=26), nullable=False),
        sa.Column("type_id", sa.String(length=26), nullable=False),
        sa.Column("value", sa.String(length=1024), nullable=False),
        sa.Column("one_item_per_value", sa.Boolean(), nullable=False),
        sa.Column("one_value_per_item", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("value <> ''", name="ck_info_item_identifiers_value_nonempty"),
        sa.ForeignKeyConstraint(
            ["info_item_id"], [f"{_SCHEMA}.info_items.info_item_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["type_id", "one_item_per_value", "one_value_per_item"],
            [
                f"{_SCHEMA}.identifier_types.id",
                f"{_SCHEMA}.identifier_types.one_item_per_value",
                f"{_SCHEMA}.identifier_types.one_value_per_item",
            ],
            name="fk_info_item_identifiers_type_flags",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "info_item_id", "type_id", "value", name="uq_info_item_identifiers_item_type_value"
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "uq_info_item_identifiers_one_item_per_value",
        "info_item_identifiers",
        ["type_id", "value"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("one_item_per_value"),
    )
    op.create_index(
        "uq_info_item_identifiers_one_value_per_item",
        "info_item_identifiers",
        ["info_item_id", "type_id"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("one_value_per_item"),
    )
    op.create_index(
        "ix_info_item_identifiers_type_value",
        "info_item_identifiers",
        ["type_id", "value"],
        schema=_SCHEMA,
    )
    op.execute(
        sa.text(
            "INSERT INTO information.identifier_types"
            " (id, slug, entity_type, display_name, full_name,"
            "  one_item_per_value, one_value_per_item, immutable, value_pattern)"
            " VALUES (:id, 'co_ulid', 'info_item', 'CO ULID',"
            "  'Cannabis Observer WordPress post ULID', true, true, true, :pattern)"
        ).bindparams(id=CO_ULID_TYPE_ID, pattern=CO_ULID_PATTERN)
    )


def downgrade() -> None:
    """Drop both tables; every identifier is lost."""
    op.drop_table("info_item_identifiers", schema=_SCHEMA)
    op.drop_table("identifier_types", schema=_SCHEMA)
