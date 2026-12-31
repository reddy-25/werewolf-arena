"""model_calls.upstream: the provider's model id that served each call (after any gateway fallback)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_calls", sa.Column("upstream", sa.String(128), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("model_calls", "upstream")
