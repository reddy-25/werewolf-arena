"""tournaments, games.tournament_id / tournament_index

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tournaments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("seed", sa.BigInteger, nullable=False),
        sa.Column("games", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("spec", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.add_column("games", sa.Column("tournament_id", postgresql.UUID(as_uuid=True),
                                     sa.ForeignKey("tournaments.id", ondelete="CASCADE")))
    op.add_column("games", sa.Column("tournament_index", sa.Integer))
    op.create_index("ix_games_tournament", "games", ["tournament_id", "tournament_index"])


def downgrade() -> None:
    op.drop_index("ix_games_tournament", "games")
    op.drop_column("games", "tournament_index")
    op.drop_column("games", "tournament_id")
    op.drop_table("tournaments")
