"""Add server-priced menu items and Razorpay order references.

Revision ID: 0002_catalog_and_payments
Revises: 0001_initial
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_catalog_and_payments"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.alter_column(
            "total",
            existing_type=sa.Float(),
            type_=sa.Numeric(12, 2),
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("razorpay_order_id", sa.String(64)))
        batch_op.add_column(sa.Column("razorpay_payment_id", sa.String(64)))
        batch_op.create_unique_constraint(
            "uq_orders_razorpay_order_id", ["razorpay_order_id"]
        )
        batch_op.create_unique_constraint(
            "uq_orders_razorpay_payment_id", ["razorpay_payment_id"]
        )

    op.create_table(
        "menu_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "restaurant_id",
            sa.String(36),
            sa.ForeignKey("restaurants.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(1000)),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("price > 0", name="ck_menu_item_price_positive"),
    )
    op.create_index("ix_menu_items_restaurant_id", "menu_items", ["restaurant_id"])

    op.create_table(
        "order_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column(
            "menu_item_id",
            sa.String(36),
            sa.ForeignKey("menu_items.id", ondelete="SET NULL"),
        ),
        sa.Column("item_name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("line_total", sa.Numeric(12, 2), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_order_item_quantity_positive"),
        sa.CheckConstraint("unit_price > 0", name="ck_order_item_price_positive"),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_table("order_items")
    op.drop_index("ix_menu_items_restaurant_id", table_name="menu_items")
    op.drop_table("menu_items")
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("uq_orders_razorpay_payment_id", type_="unique")
        batch_op.drop_constraint("uq_orders_razorpay_order_id", type_="unique")
        batch_op.drop_column("razorpay_payment_id")
        batch_op.drop_column("razorpay_order_id")
        batch_op.alter_column(
            "total",
            existing_type=sa.Numeric(12, 2),
            type_=sa.Float(),
            existing_nullable=False,
        )
