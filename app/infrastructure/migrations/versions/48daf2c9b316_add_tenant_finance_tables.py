"""Add tenant finance tables.

Revision ID: 48daf2c9b316
Revises: f3a1c8d5e7b2
"""

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "48daf2c9b316"
down_revision: str = "f3a1c8d5e7b2"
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
        "finance_reports",
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("partner_id", sa.BigInteger(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("business_id", "campaign_id", "date_from", "date_to"),
    )
    op.create_table(
        "finance_sync_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'failed')",
            name="ck_finance_sync_jobs_status",
        ),
    )
    op.create_index(
        "uq_finance_sync_jobs_pending_range",
        "finance_sync_jobs",
        ["business_id", "campaign_id", "date_from", "date_to"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "finance_purchases",
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("shop_sku", sa.String(255), nullable=False),
        sa.Column("supplier", sa.String(255), nullable=True),
        sa.Column("cost_price", sa.Numeric(16, 2), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("business_id", "campaign_id", "order_id", "shop_sku"),
    )
    op.create_table(
        "finance_cost_prices",
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("shop_sku", sa.String(255), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("cost_price", sa.Numeric(16, 2), nullable=False),
        sa.PrimaryKeyConstraint("business_id", "shop_sku", "effective_from"),
    )
    op.create_table(
        "finance_forecasts",
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("shop_sku", sa.String(255), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("business_id", "campaign_id", "shop_sku"),
    )
    op.create_table(
        "finance_order_forecasts",
        sa.Column("business_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("shop_sku", sa.String(255), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("business_id", "campaign_id", "order_id", "shop_sku"),
    )


def downgrade() -> None:
    if not _is_tenant():
        return

    op.drop_table("finance_order_forecasts")
    op.drop_table("finance_forecasts")
    op.drop_table("finance_cost_prices")
    op.drop_table("finance_purchases")
    op.drop_table("finance_sync_jobs")
    op.drop_table("finance_reports")
