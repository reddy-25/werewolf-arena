from collections import Counter

import pytest
from opentelemetry.trace import NoOpTracer

from app.domain.config import GameConfig
from app.domain.errors import ConfigError
from app.domain.leaderboard import GameSample, build_leaderboard, fit_ratings
from app.domain.metrics import GameMetrics, PlayerMetrics
from app.domain.roles import STANDARD_SEVEN, Role, Team, team_of
from app.domain.schedule import balanced_seats
from app.llm.router import ModelRouter
from app.repositories.records import GameStatus, TournamentStatus
from app.services.games import GameService
from app.services.players import PlayerFactory
from app.services.prompts import PromptBuilder
from app.services.tournaments import TournamentService, TournamentSpec
from app.services.worker import GameWorker

from .conftest import fixed_clock
from .test_llm_player import FakeLLM


@pytest.fixture
def tournaments(repos, runner):
    router = ModelRouter(NoOpTracer(), gateway=FakeLLM())
    games = GameService(repos, runner, PlayerFactory(router, PromptBuilder(), 0.7), GameWorker(1), fixed_clock)
    return TournamentService(repos, games, fixed_clock)


def test_balanced_schedule_gives_every_entrant_every_role_equally_and_two_different_wolves():
    entrants = ["a", "b", "c", "random"]
    counts: Counter[tuple[str, Role]] = Counter()
    for index in range(8):
        seats = balanced_seats(entrants, STANDARD_SEVEN, index, seed=3)
        wolves = [s.entrant for s in seats if s.role is Role.WEREWOLF]
        assert len(set(wolves)) == 2
        counts.update((s.entrant, s.role) for s in seats)
    for e in entrants:
        assert (counts[e, Role.WEREWOLF], counts[e, Role.SEER], counts[e, Role.DOCTOR], counts[e, Role.VILLAGER]) == (4, 2, 2, 6)


async def test_tournament_runs_in_chunks_resumes_and_reports(tournaments, repos):
    spec = TournamentSpec("t1", ["fake-model", "random"], games=4, seed=9, config=GameConfig(discussion_rounds=1))
    t = await tournaments.create(spec)
    with pytest.raises(ConfigError):
        await tournaments.create(spec)

    first = await tournaments.run(t.id, max_games=3)
    assert (first.ran_now, first.finished, first.remaining) == (3, 3, 1)
    assert first.tournament.status is TournamentStatus.RUNNING
    second = await tournaments.run(t.id)
    assert (second.ran_now, second.remaining) == (1, 0) and second.tournament.status is TournamentStatus.FINISHED
    assert (await tournaments.run(t.id)).ran_now == 0  # nothing left: finished games are never replayed

    played = await repos.games.for_tournament(t.id)
    assert [g.tournament_index for g in played] == [0, 1, 2, 3]
    assert all(g.status is GameStatus.FINISHED and g.seed == 9000 + g.tournament_index for g in played)
    roster = await repos.games.players(played[1].id)
    expected = balanced_seats(spec.entrants, STANDARD_SEVEN, 1, 9)
    assert [(p.model or p.kind, p.role) for p in roster] == [(s.entrant, s.role.value) for s in expected]

    report = (await tournaments.report(t.id, bootstrap_samples=50)).to_dict()
    lb, cost = report["leaderboard"], report["cost"]
    assert lb["games"] == 4 and {r["entrant"] for r in lb["rows"]} == {"fake-model", "random"}
    assert all(r["wolf_seats"] == 4 and r["village_seats"] == 10 for r in lb["rows"])
    win = lb["rows"][0]["win_rate"]
    assert win["low"] <= win["value"] <= win["high"]
    assert cost["model_calls"] == sum(g.model_calls for g in played) > 0
    assert cost["by_kind"]["suspect"] == cost["poll_calls"] < cost["every_turn_poll_calls"]
    assert cost["every_turn_model_calls"] > cost["model_calls"]


def _game(winner: Team, wolves: tuple[str, str], village: tuple[str, ...]) -> GameSample:
    roles = [Role.WEREWOLF, Role.WEREWOLF, Role.SEER, Role.DOCTOR, Role.VILLAGER, Role.VILLAGER, Role.VILLAGER]
    entrants = [*wolves, *village]
    players = {f"p{i}": PlayerMetrics(f"p{i}", r, team_of(r), team_of(r) is winner, True) for i, r in enumerate(roles)}
    return GameSample(0, GameMetrics(winner, 2, players), {f"p{i}": e for i, e in enumerate(entrants)})


def test_rating_ranks_the_entrant_whose_side_keeps_winning_first():
    strong_wolves = [_game(Team.WOLVES, ("A", "B"), ("C",) * 5) for _ in range(6)]
    strong_village = [_game(Team.VILLAGE, ("C", "B"), ("A",) * 5) for _ in range(6)]
    games = strong_wolves + strong_village
    ratings = fit_ratings(games, ["A", "B", "C"])
    assert ratings["A"] > ratings["B"] > ratings["C"]
    board = build_leaderboard(games, samples=100)
    assert [r.entrant for r in board.rows] == ["A", "B", "C"]


@pytest.fixture
def fake_tournaments(repos, runner):
    from app.llm.fake import FakeClient

    router = ModelRouter(NoOpTracer(), gateway=None, fake=FakeClient())
    games = GameService(repos, runner, PlayerFactory(router, PromptBuilder(), 0.7), GameWorker(1), fixed_clock)
    return TournamentService(repos, games, fixed_clock)


async def test_cost_cap_stops_the_tournament_and_never_overshoots_by_more_than_a_call(fake_tournaments, repos):
    spec = TournamentSpec("capped", ["fake/a", "fake/b#strategist"], games=6, seed=1,
                          config=GameConfig(discussion_rounds=1), cost_cap_usd=0.05)
    t = await fake_tournaments.create(spec)
    progress = await fake_tournaments.run(t.id)
    assert progress.tournament.status is TournamentStatus.CAPPED and progress.remaining > 0
    costs = [c["cost_usd"] for g in await repos.games.for_tournament(t.id) for c in await repos.calls.for_game(g.id)]
    biggest_call = max(costs)
    assert progress.spent_usd <= 0.05 + biggest_call
    assert (await fake_tournaments.run(t.id)).ran_now == 0  # a capped tournament does not start more games


async def test_prompt_variants_are_separate_agents(fake_tournaments, repos):
    t = await fake_tournaments.create(TournamentSpec("agents", ["fake/a", "fake/a#strategist"], games=2, seed=2,
                                                     config=GameConfig(discussion_rounds=1)))
    await fake_tournaments.run(t.id)
    report = await fake_tournaments.report(t.id, bootstrap_samples=10)
    assert {r.entrant for r in report.leaderboard.rows} == {"fake/a", "fake/a#strategist"}
    fake_a = report.cost["by_model"]["fake/a"]
    assert fake_a["served_by"] == {"fake fake/a": fake_a["calls"]}  # provider and upstream model reach the report
    game = (await repos.games.for_tournament(t.id))[0]
    calls = await repos.calls.for_game(game.id)
    variant_of = {p.name: p.variant for p in await repos.games.players(game.id)}
    for c in calls:
        assert ("Strategy notes." in c["messages"][0]["content"]) == (variant_of[c["player"]] == "strategist")
    with pytest.raises(ConfigError, match="unknown prompt variant"):
        await fake_tournaments.create(TournamentSpec("bad", ["fake/a#nope"], games=1))
