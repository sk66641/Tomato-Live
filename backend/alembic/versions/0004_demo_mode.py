"""Add demo users and demo transaction markers.

Revision ID: 0004_demo_mode
Revises: 0003_workspace_applications
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_demo_mode"
down_revision = "0003_workspace_applications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "restaurants",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "riders",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "demo_users",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column(
        "orders",
        sa.Column(
            "is_demo",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("orders", "is_demo")
    op.drop_table("demo_users")
    op.drop_column("riders", "is_active")
    op.drop_column("restaurants", "is_active")
