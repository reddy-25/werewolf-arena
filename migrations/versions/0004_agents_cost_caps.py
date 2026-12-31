"""players.variant (prompt variants as agents) and tournaments.cost_cap_usd

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("players", sa.Column("variant", sa.String(32), nullable=False, server_default="baseline"))
    op.add_column("tournaments", sa.Column("cost_cap_usd", sa.Float))


def downgrade() -> None:
    op.drop_column("tournaments", "cost_cap_usd")
    op.drop_column("players", "variant")
