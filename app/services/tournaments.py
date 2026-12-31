"""Seeded, resumable tournaments with balanced roles, plus the leaderboard and the cost report built from their logs."""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.config import GameConfig, PollMode
from app.domain.errors import ConfigError
from app.domain.leaderboard import GameSample, Leaderboard, build_leaderboard
from app.domain.metrics import compute_metrics
from app.domain.schedule import balanced_seats, is_balanced
from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import GameRecord, GameStatus, TournamentRecord, TournamentStatus
from app.services.games import GameService, GameSpec
from app.services.players import entrant_label, parse_entrant

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TournamentSpec:
    name: str
    entrants: Sequence[str]
    games: int
    seed: int = 1
    config: GameConfig = field(default_factory=GameConfig)


@dataclass(frozen=True, slots=True)
class TournamentProgress:
    tournament: TournamentRecord
    finished: int
    failed: int
    remaining: int
    ran_now: int = 0


@dataclass(frozen=True, slots=True)
class TournamentReport:
    tournament: TournamentRecord
    leaderboard: Leaderboard
    cost: dict[str, Any]
    games: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        t = self.tournament
        return {
            "tournament": {"id": str(t.id), "name": t.name, "seed": t.seed, "games": t.games, "status": t.status.value,
                           "entrants": t.spec["entrants"], "config": t.spec["config"],
                           "created_at": t.created_at.isoformat(),
                           "finished_at": t.finished_at.isoformat() if t.finished_at else None},
            "leaderboard": self.leaderboard.to_dict(),
            "cost": self.cost,
            "games": self.games,
        }


class TournamentService:
    def __init__(self, repos: Repositories, games: GameService, clock: Callable[[], datetime]) -> None:
        self._repos = repos
        self._games = games
        self._clock = clock

    async def create(self, spec: TournamentSpec) -> TournamentRecord:
        if spec.games < 1:
            raise ConfigError("a tournament needs at least one game")
        for entrant in spec.entrants:
            self._games.check_player(parse_entrant(entrant))
        balanced_seats(spec.entrants, spec.config.roles, 0, spec.seed)  # validates the entrant list
        if not is_balanced(spec.entrants, spec.games):
            log.warning("game count is not a multiple of the entrant count; roles will be slightly unbalanced",
                        extra={"games": spec.games, "entrants": len(spec.entrants)})
        if await self._repos.tournaments.get_by_name(spec.name) is not None:
            raise ConfigError(f"a tournament named '{spec.name}' already exists")
        record = TournamentRecord(
            id=uuid.uuid4(), name=spec.name, seed=spec.seed, games=spec.games, created_at=self._clock(),
            spec={"entrants": list(spec.entrants), "config": spec.config.to_dict()},
        )
        await self._repos.tournaments.create(record)
        return record

    async def get(self, tournament_id: uuid.UUID) -> TournamentRecord:
        t = await self._repos.tournaments.get(tournament_id)
        if t is None:
            raise NotFoundError(str(tournament_id))
        return t

    async def get_by_name(self, name: str) -> TournamentRecord | None:
        return await self._repos.tournaments.get_by_name(name)

    async def list_all(self) -> list[TournamentRecord]:
        return await self._repos.tournaments.list_all()

    async def progress(self, tournament_id: uuid.UUID, ran_now: int = 0) -> TournamentProgress:
        t = await self.get(tournament_id)
        games = await self._repos.games.for_tournament(tournament_id)
        done = {g.tournament_index for g in games if g.status is GameStatus.FINISHED}
        failed = sum(g.status is GameStatus.FAILED for g in games)
        return TournamentProgress(t, len(done), failed, t.games - len(done), ran_now)

    async def run(self, tournament_id: uuid.UUID, max_games: int | None = None,
                  on_game: Callable[[GameRecord], Any] | None = None) -> TournamentProgress:
        """Play the games that have no finished record yet, in index order. Safe to call again after a crash or a
        partial run: finished games are skipped, failed or interrupted ones are played again from the same seed."""
        t = await self.get(tournament_id)
        config = GameConfig.from_dict(t.spec["config"])
        entrants: list[str] = t.spec["entrants"]
        existing = await self._repos.games.for_tournament(tournament_id)
        done = {g.tournament_index for g in existing if g.status is GameStatus.FINISHED}
        todo = [i for i in range(t.games) if i not in done]
        if max_games is not None:
            todo = todo[:max_games]
        if todo and t.status is not TournamentStatus.RUNNING:
            t.status = TournamentStatus.RUNNING
            await self._repos.tournaments.save(t)
        ran = 0
        for index in todo:
            seats = balanced_seats(entrants, config.roles, index, t.seed)
            spec = GameSpec(players=[parse_entrant(s.entrant) for s in seats], seed=t.seed * 1000 + index,
                            config=config, roles=[s.role for s in seats], tournament_id=t.id, tournament_index=index)
            try:
                game = await self._games.run_inline(spec)
            except Exception:
                log.exception("tournament game failed", extra={"tournament": t.name, "index": index})
                continue
            ran += 1
            if on_game is not None:
                on_game(game)
        progress = await self.progress(tournament_id, ran)
        if progress.remaining == 0:
            t = progress.tournament
            t.status, t.finished_at = TournamentStatus.FINISHED, self._clock()
            await self._repos.tournaments.save(t)
            progress = await self.progress(tournament_id, ran)
        return progress

    async def finished_games(self, tournament_id: uuid.UUID) -> list[GameRecord]:
        """The latest finished game for every index."""
        latest: dict[int, GameRecord] = {}
        for g in await self._repos.games.for_tournament(tournament_id):
            if g.status is GameStatus.FINISHED and g.tournament_index is not None:
                prev = latest.get(g.tournament_index)
                if prev is None or g.created_at >= prev.created_at:
                    latest[g.tournament_index] = g
        return [latest[i] for i in sorted(latest)]

    async def report(self, tournament_id: uuid.UUID, bootstrap_samples: int = 1000) -> TournamentReport:
        t = await self.get(tournament_id)
        games = await self.finished_games(tournament_id)
        samples: list[GameSample] = []
        summaries: list[dict[str, Any]] = []
        poll_calls = every_turn_polls = defaults = 0
        for g in games:
            events = await self._repos.events.for_game(g.id)
            players = await self._repos.games.players(g.id)
            metrics = compute_metrics(events)
            entrant_of = {p.name: entrant_label(p.kind, p.model) for p in players}
            samples.append(GameSample(g.tournament_index or 0, metrics, entrant_of))
            # Poll calls of model-backed players only, so the counterfactual matches the logged model calls.
            llm_seats = [pm for name, pm in metrics.players.items() if entrant_of[name] != "random"]
            poll_calls += sum(pm.polls for pm in llm_seats)
            every_turn_polls += sum(pm.every_turn_polls for pm in llm_seats)
            defaults += sum(pm.defaulted_actions for pm in metrics.players.values())
            summaries.append({
                "index": g.tournament_index, "game_id": str(g.id), "seed": g.seed, "winner": g.winner,
                "days": g.days, "model_calls": g.model_calls, "cost_usd": round(g.cost_usd, 6),
                "wall_s": round(g.wall_ms / 1000, 1),
                "seats": [{"name": p.name, "entrant": entrant_of[p.name], "role": p.role} for p in players],
            })
        leaderboard = build_leaderboard(samples, samples=bootstrap_samples, seed=t.seed)
        cost = await self._cost(games, poll_calls, every_turn_polls, defaults,
                                PollMode(t.spec["config"].get("poll_mode", PollMode.DAY_START.value)))
        return TournamentReport(t, leaderboard, cost, summaries)

    async def _cost(self, games: Sequence[GameRecord], poll_calls: int, every_turn_polls: int, defaults: int,
                    poll_mode: PollMode) -> dict[str, Any]:
        usage = await self._repos.calls.usage([g.id for g in games])
        by_model: dict[str, dict[str, float]] = {}
        by_kind: dict[str, int] = {}
        for u in usage:
            m = by_model.setdefault(u.model, {"calls": 0, "retries": 0, "failed": 0, "prompt_tokens": 0,
                                              "completion_tokens": 0, "cost_usd": 0.0, "latency_ms_total": 0.0})
            m["calls"] += u.calls
            m["retries"] += u.retries
            m["failed"] += u.failed
            m["prompt_tokens"] += u.prompt_tokens
            m["completion_tokens"] += u.completion_tokens
            m["cost_usd"] += u.cost_usd
            m["latency_ms_total"] += u.latency_ms_total
            by_kind[u.kind] = by_kind.get(u.kind, 0) + u.calls
        for m in by_model.values():
            m["mean_latency_ms"] = round(m.pop("latency_ms_total") / m["calls"], 1) if m["calls"] else 0.0
            m["cost_usd"] = round(m["cost_usd"], 6)
        calls = sum(by_kind.values())
        out: dict[str, Any] = {
            "games": len(games),
            "model_calls": calls,
            "retries": sum(u.retries for u in usage),
            "failed_calls": sum(u.failed for u in usage),
            "defaulted_actions": defaults,
            "prompt_tokens": sum(u.prompt_tokens for u in usage),
            "completion_tokens": sum(u.completion_tokens for u in usage),
            "cost_usd": round(sum(u.cost_usd for u in usage), 6),
            "wall_s": round(sum(g.wall_ms for g in games) / 1000, 1),
            "by_model": by_model,
            "by_kind": by_kind,
            "poll_mode": poll_mode.value,
            "poll_calls": poll_calls,
        }
        if poll_mode is PollMode.DAY_START and calls:
            # The same games with a poll after every speech: every other call stays, the poll count grows.
            out["every_turn_poll_calls"] = every_turn_polls
            out["every_turn_model_calls"] = calls - poll_calls + every_turn_polls
        return out
