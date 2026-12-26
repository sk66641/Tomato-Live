"""Rename demo-specific evaluation data identifiers.

Revision ID: 0005_open_evaluation
Revises: 0004_demo_mode
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_open_evaluation"
down_revision = "0004_demo_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.rename_table("demo_users", "evaluation_participants")
    with op.batch_alter_table("orders") as batch_op:
        batch_op.alter_column(
            "is_demo",
            new_column_name="is_evaluation",
            existing_type=sa.Boolean(),
            existing_nullable=False,
            existing_server_default=sa.text("false"),
        )
    op.execute(
        sa.text(
            "UPDATE orders SET razorpay_order_id = 'evaluation_' || id "
            "WHERE is_evaluation = true "
            "AND razorpay_order_id = 'demo_' || id"
        )
    )
    op.execute(
        sa.text(
            "UPDATE orders SET razorpay_payment_id = 'evaluation_payment_' || id "
            "WHERE is_evaluation = true "
            "AND razorpay_payment_id = 'demo_payment_' || id"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE orders SET razorpay_order_id = 'demo_' || id "
            "WHERE is_evaluation = true "
            "AND razorpay_order_id = 'evaluation_' || id"
        )
    )
    op.execute(
        sa.text(
            "UPDATE orders SET razorpay_payment_id = 'demo_payment_' || id "
            "WHERE is_evaluation = true "
            "AND razorpay_payment_id = 'evaluation_payment_' || id"
        )
    )
    with op.batch_alter_table("orders") as batch_op:
        batch_op.alter_column(
            "is_evaluation",
            new_column_name="is_demo",
            existing_type=sa.Boolean(),
            existing_nullable=False,
            existing_server_default=sa.text("false"),
        )
    op.rename_table("evaluation_participants", "demo_users")
