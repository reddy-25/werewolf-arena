"""game_actions (replay log) and worker leases on games

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "game_actions",
        sa.Column("game_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("games.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("idx", sa.Integer, primary_key=True),
        sa.Column("player", sa.String(32), nullable=False),
        sa.Column("action", postgresql.JSONB, nullable=False),
        sa.Column("defaulted", sa.Text),
    )
    op.add_column("games", sa.Column("lease_owner", sa.String(64)))
    op.add_column("games", sa.Column("lease_until", sa.DateTime(timezone=True)))
    # Workers look for queued games, and for running games whose lease has expired.
    op.create_index("ix_games_claim", "games", ["status", "lease_until", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_games_claim", "games")
    op.drop_column("games", "lease_until")
    op.drop_column("games", "lease_owner")
    op.drop_table("game_actions")
