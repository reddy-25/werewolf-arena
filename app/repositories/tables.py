from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData()

tournaments = Table(
    "tournaments",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", String(64), nullable=False, unique=True),
    Column("seed", BigInteger, nullable=False),
    Column("games", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("spec", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Column("cost_cap_usd", Float),
)

games = Table(
    "games",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("seed", BigInteger, nullable=False),
    Column("status", String(16), nullable=False),
    Column("config", JSONB, nullable=False),
    Column("winner", String(16)),
    Column("end_reason", Text),
    Column("days", Integer, nullable=False, server_default="0"),
    Column("error", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("model_calls", Integer, nullable=False, server_default="0"),
    Column("prompt_tokens", BigInteger, nullable=False, server_default="0"),
    Column("completion_tokens", BigInteger, nullable=False, server_default="0"),
    Column("cost_usd", Float, nullable=False, server_default="0"),
    Column("wall_ms", Float, nullable=False, server_default="0"),
    Column("tournament_id", UUID(as_uuid=True), ForeignKey("tournaments.id", ondelete="CASCADE")),
    Column("tournament_index", Integer),
    Column("lease_owner", String(64)),
    Column("lease_until", DateTime(timezone=True)),
    Index("ix_games_status_created", "status", "created_at"),
    Index("ix_games_tournament", "tournament_id", "tournament_index"),
    Index("ix_games_claim", "status", "lease_until", "created_at"),
)

players = Table(
    "players",
    metadata,
    Column("game_id", UUID(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), primary_key=True),
    Column("seat", Integer, primary_key=True),
    Column("name", String(32), nullable=False),
    Column("role", String(16), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("model", String(128)),
    Column("variant", String(32), nullable=False, server_default="baseline"),
)

events = Table(
    "events",
    metadata,
    Column("game_id", UUID(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("day", Integer, nullable=False),
    Column("phase", String(16), nullable=False),
    Column("type", String(32), nullable=False),
    Column("actor", String(32)),
    Column("visibility", JSONB, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

game_actions = Table(
    "game_actions",
    metadata,
    Column("game_id", UUID(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), primary_key=True),
    Column("idx", Integer, primary_key=True),
    Column("player", String(32), nullable=False),
    Column("action", JSONB, nullable=False),
    Column("defaulted", Text),
)

model_calls = Table(
    "model_calls",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("game_id", UUID(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), nullable=False),
    Column("player", String(32), nullable=False),
    Column("event_seq", Integer, nullable=False),
    Column("kind", String(16), nullable=False),
    Column("model", String(128), nullable=False),
    Column("provider", String(32), nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("messages", JSONB, nullable=False),
    Column("response", Text, nullable=False),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("latency_ms", Float, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("error", Text),
    Column("upstream", String(128), nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Index("ix_model_calls_game", "game_id", "id"),
)
