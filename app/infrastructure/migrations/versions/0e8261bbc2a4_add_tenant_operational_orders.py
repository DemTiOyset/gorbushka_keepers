"""Baseline tenant operational orders and link stock by order ID.

Revision ID: 0e8261bbc2a4
Revises: 48daf2c9b316
"""

import sqlalchemy as sa
from alembic import context, op

revision: str = "0e8261bbc2a4"
down_revision: str = "48daf2c9b316"
branch_labels = None
depends_on = None


def _is_tenant() -> bool:
    db_type = context.get_x_argument(as_dictionary=True).get("db_type")
    tag = context.get_tag_argument()
    return "system" not in (db_type, tag) and "tenant" in (db_type, tag)


def upgrade() -> None:
    if not _is_tenant():
        return

    op.create_table(
        "orders",
        sa.Column("order_id", sa.BigInteger(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("expected_payout", sa.Numeric(10, 2), nullable=False),
        sa.Column("payout", sa.Numeric(10, 2), nullable=True),
        sa.Column("is_cancelled", sa.Boolean(), nullable=False),
        sa.Column("is_cancelled_finished", sa.Boolean(), nullable=False),
        sa.Column("has_returned", sa.Boolean(), nullable=False),
        sa.Column("last_update_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_cancel_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_return_time", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    op.create_table(
        "order_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("offer_id", sa.String(), nullable=False),
        sa.Column("offer_name", sa.String(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("payment", sa.Numeric(10, 2), nullable=False),
        sa.Column("subsidy", sa.Numeric(10, 2), nullable=False),
        sa.Column("cashback", sa.Numeric(10, 2), nullable=False),
        sa.Column("vat", sa.Numeric(10, 2), nullable=False),
        sa.Column("returned_count", sa.Integer(), nullable=True),
        sa.Column("is_returned_finished", sa.Boolean(), nullable=False),
        sa.Column("return_type", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["order_id"], ["orders.order_id"]),
        if_not_exists=True,
    )
    op.create_index(
        "ix_order_items_order_id", "order_items", ["order_id"], if_not_exists=True
    )
    # Widen legacy INTEGER IDs without replacing tables or discarding rows.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'orders'::regclass
                       AND attname = 'order_id' AND atttypid = 'integer'::regtype) THEN
                ALTER TABLE orders ALTER COLUMN order_id TYPE BIGINT;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'order_items'::regclass
                       AND attname = 'order_id' AND atttypid = 'integer'::regtype) THEN
                ALTER TABLE order_items ALTER COLUMN order_id TYPE BIGINT;
            END IF;
        END;
        $$
    """)
    op.create_table(
        "stock_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_posting_number", sa.String(50), nullable=True),
        sa.Column("supplier", sa.String(), nullable=False),
        sa.Column("serial_number", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("purchase_price", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )

    # Keep the legacy string but do not derive order IDs from it.
    op.execute("ALTER TABLE stock_items ADD COLUMN IF NOT EXISTS order_id BIGINT")
    op.execute("""
        ALTER TABLE stock_items
            ALTER COLUMN order_id DROP NOT NULL,
            ALTER COLUMN order_posting_number DROP NOT NULL
    """)
    # Match the referenced columns, not the name of any preexisting FK.
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                  FROM pg_constraint c
                  JOIN pg_attribute src
                    ON src.attrelid = c.conrelid AND c.conkey = ARRAY[src.attnum]
                  JOIN pg_attribute dst
                    ON dst.attrelid = c.confrelid AND c.confkey = ARRAY[dst.attnum]
                 WHERE c.contype = 'f'
                   AND c.conrelid = 'stock_items'::regclass
                   AND c.confrelid = 'orders'::regclass
                   AND src.attname = 'order_id'
                   AND dst.attname = 'order_id'
            ) THEN
                ALTER TABLE stock_items ADD CONSTRAINT fk_stock_items_order_id_orders
                    FOREIGN KEY (order_id) REFERENCES orders (order_id);
            END IF;
        END;
        $$
    """)
    op.create_index(
        "ix_stock_items_order_posting_number",
        "stock_items",
        ["order_posting_number"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_stock_items_order_id", "stock_items", ["order_id"], if_not_exists=True
    )


def downgrade() -> None:
    """Keep the operational schema and data, including any preexisting tables."""
