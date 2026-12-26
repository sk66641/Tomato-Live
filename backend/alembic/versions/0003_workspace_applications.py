"""Add workspace onboarding applications.

Revision ID: 0003_workspace_applications
Revises: 0002_catalog_and_payments
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_workspace_applications"
down_revision = "0002_catalog_and_payments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_applications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("workspace", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("restaurant_name", sa.String(200)),
        sa.Column("restaurant_lat", sa.Float()),
        sa.Column("restaurant_lng", sa.Float()),
        sa.Column("vehicle_type", sa.String(80)),
        sa.Column("review_notes", sa.String(1000)),
        sa.Column("reviewed_by", sa.String(36)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "workspace IN ('restaurant', 'rider')",
            name="ck_workspace_application_workspace",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_workspace_application_status",
        ),
        sa.UniqueConstraint(
            "user_id", "workspace", name="uq_workspace_application_user_workspace"
        ),
    )
    op.create_index(
        "ix_workspace_applications_user_id",
        "workspace_applications",
        ["user_id"],
    )
    op.create_index(
        "ix_workspace_applications_status",
        "workspace_applications",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_workspace_applications_status",
        table_name="workspace_applications",
    )
    op.drop_index(
        "ix_workspace_applications_user_id",
        table_name="workspace_applications",
    )
    op.drop_table("workspace_applications")
