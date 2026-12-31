"""Tournament leaderboard: per-entrant metrics and a team rating, each with a 95% bootstrap confidence interval.

The unit of resampling is the game (players within a game are not independent), so every interval comes from
re-drawing whole games with replacement and recomputing the statistic.

Rating: a Bradley-Terry model for team games. For a game with a winner,
    P(wolves win) = sigmoid(h + mean(r over wolf seats) - mean(r over village seats))
where h absorbs the side advantage. Ratings are fitted by gradient ascent with a small L2 prior (which also pins
the mean rating at 0), then shown on an Elo-like scale: 1500 + r * 400 / ln(10). Games with no winner are left out
of the rating.
"""

import math
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from app.domain.metrics import GameMetrics, PlayerMetrics
from app.domain.roles import Team

ELO_SCALE = 400 / math.log(10)


@dataclass(frozen=True, slots=True)
class GameSample:
    index: int
    metrics: GameMetrics
    entrant_of: Mapping[str, str]  # player name -> entrant (a model id, an agent name or "random")


@dataclass(frozen=True, slots=True)
class Estimate:
    value: float | None
    low: float | None
    high: float | None
    n: int  # the sample size behind the point estimate (seats, votes, polls ...)

    def to_dict(self) -> dict[str, float | int | None]:
        def r(x: float | None) -> float | None:
            return None if x is None else round(x, 4)

        return {"value": r(self.value), "low": r(self.low), "high": r(self.high), "n": self.n}


@dataclass(frozen=True, slots=True)
class EntrantRow:
    entrant: str
    seats: int
    wolf_seats: int
    village_seats: int
    rating: Estimate
    win_rate: Estimate
    wolf_win_rate: Estimate
    village_win_rate: Estimate
    wolf_survival: Estimate
    detection: Estimate  # village seats: share of non-abstain votes that hit a wolf
    suspicion_accuracy: Estimate  # village seats: share of poll answers naming a wolf
    persuasion: Estimate  # aligned swings per speech; only measured with poll_mode=every_turn
    default_rate: Estimate  # defaulted actions per decision

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"entrant": self.entrant, "seats": self.seats, "wolf_seats": self.wolf_seats,
                                  "village_seats": self.village_seats}
        for name in ("rating", "win_rate", "wolf_win_rate", "village_win_rate", "wolf_survival", "detection",
                     "suspicion_accuracy", "persuasion", "default_rate"):
            out[name] = getattr(self, name).to_dict()
        return out


@dataclass(frozen=True, slots=True)
class Leaderboard:
    games: int
    decided_games: int
    wolf_wins: int
    village_wins: int
    bootstrap_samples: int
    rows: list[EntrantRow] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {"games": self.games, "decided_games": self.decided_games, "wolf_wins": self.wolf_wins,
                "village_wins": self.village_wins, "bootstrap_samples": self.bootstrap_samples,
                "rows": [r.to_dict() for r in self.rows]}


# ---- per-entrant pooled statistics --------------------------------------------------------------------------------

Ratio = tuple[float, float]  # numerator, denominator
Stat = Callable[[Sequence[GameSample], str], Ratio]


def _seats(games: Sequence[GameSample], entrant: str, team: Team | None = None) -> Iterator[PlayerMetrics]:
    for g in games:
        for player, pm in g.metrics.players.items():
            if g.entrant_of[player] == entrant and (team is None or pm.team is team):
                yield pm


def _win(team: Team | None) -> Stat:
    def stat(games: Sequence[GameSample], entrant: str) -> Ratio:
        seats = list(_seats(games, entrant, team))
        return sum(pm.won for pm in seats), len(seats)

    return stat


def _wolf_survival(games: Sequence[GameSample], entrant: str) -> Ratio:
    seats = list(_seats(games, entrant, Team.WOLVES))
    return sum(pm.survived for pm in seats), len(seats)


def _detection(games: Sequence[GameSample], entrant: str) -> Ratio:
    seats = list(_seats(games, entrant, Team.VILLAGE))
    return sum(pm.votes_on_wolves for pm in seats), sum(pm.votes_cast for pm in seats)


def _suspicion(games: Sequence[GameSample], entrant: str) -> Ratio:
    seats = list(_seats(games, entrant, Team.VILLAGE))
    return sum(pm.polls_on_wolves for pm in seats), sum(pm.polls_answered for pm in seats)


def _persuasion(games: Sequence[GameSample], entrant: str) -> Ratio:
    seats = [pm for g in games if g.metrics.persuasion_measured
             for player, pm in g.metrics.players.items() if g.entrant_of[player] == entrant]
    return sum(pm.aligned_swings for pm in seats), sum(pm.speeches for pm in seats)


def _defaults(games: Sequence[GameSample], entrant: str) -> Ratio:
    seats = list(_seats(games, entrant))
    return sum(pm.defaulted_actions for pm in seats), sum(pm.decisions for pm in seats)


# ---- rating ---------------------------------------------------------------------------------------------------------

def fit_ratings(games: Sequence[GameSample], entrants: Sequence[str], iterations: int = 400, lr: float = 4.0,
                l2: float = 0.05) -> dict[str, float]:
    """Return Elo-scale ratings. Games without a winner are ignored."""
    index = {e: i for i, e in enumerate(entrants)}
    rows: list[tuple[list[float], float]] = []
    for g in games:
        if g.metrics.winner is None:
            continue
        x = [0.0] * len(entrants)
        wolves = [p for p, pm in g.metrics.players.items() if pm.team is Team.WOLVES]
        village = [p for p, pm in g.metrics.players.items() if pm.team is Team.VILLAGE]
        for p in wolves:
            x[index[g.entrant_of[p]]] += 1 / len(wolves)
        for p in village:
            x[index[g.entrant_of[p]]] -= 1 / len(village)
        rows.append((x, 1.0 if g.metrics.winner is Team.WOLVES else 0.0))
    r = [0.0] * len(entrants)
    h = 0.0
    if not rows:
        return {e: 1500.0 for e in entrants}
    n = len(rows)
    for _ in range(iterations):
        grad = [-l2 * ri for ri in r]
        grad_h = 0.0
        for x, y in rows:
            z = h + sum(xi * ri for xi, ri in zip(x, r, strict=True))
            residual = y - 1 / (1 + math.exp(-z))
            grad_h += residual
            for i, xi in enumerate(x):
                if xi:
                    grad[i] += residual * xi
        h += lr * grad_h / n
        r = [ri + lr * gi / n for ri, gi in zip(r, grad, strict=True)]
    return {e: 1500 + ELO_SCALE * r[index[e]] for e in entrants}


# ---- aggregation ----------------------------------------------------------------------------------------------------

def _percentile(sorted_values: Sequence[float], q: float) -> float:
    k = (len(sorted_values) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def _ci(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    values.sort()
    return _percentile(values, 0.025), _percentile(values, 0.975)


def build_leaderboard(games: Sequence[GameSample], *, samples: int = 1000, seed: int = 0) -> Leaderboard:
    games = sorted(games, key=lambda g: g.index)
    entrants = sorted({e for g in games for e in g.entrant_of.values()})
    stats: dict[str, Stat] = {
        "win_rate": _win(None), "wolf_win_rate": _win(Team.WOLVES), "village_win_rate": _win(Team.VILLAGE),
        "wolf_survival": _wolf_survival, "detection": _detection, "suspicion_accuracy": _suspicion,
        "persuasion": _persuasion, "default_rate": _defaults,
    }
    rng = random.Random(seed)
    boot: dict[tuple[str, str], list[float]] = {}
    for _ in range(samples if games else 0):
        resample = [games[rng.randrange(len(games))] for _ in games]
        ratings = fit_ratings(resample, entrants, iterations=200)
        for e in entrants:
            boot.setdefault((e, "rating"), []).append(ratings[e])
            for name, stat in stats.items():
                num, den = stat(resample, e)
                if den:
                    boot.setdefault((e, name), []).append(num / den)

    point_ratings = fit_ratings(games, entrants)
    rows = []
    for e in entrants:
        def est(name: str, e: str = e) -> Estimate:
            num, den = stats[name](games, e)
            low, high = _ci(boot.get((e, name), []))
            return Estimate(num / den if den else None, low, high, int(den))

        low, high = _ci(boot.get((e, "rating"), []))
        seats = list(_seats(games, e))
        rows.append(EntrantRow(
            entrant=e, seats=len(seats), wolf_seats=sum(pm.team is Team.WOLVES for pm in seats),
            village_seats=sum(pm.team is Team.VILLAGE for pm in seats),
            rating=Estimate(point_ratings[e], low, high, sum(g.metrics.winner is not None for g in games)),
            win_rate=est("win_rate"), wolf_win_rate=est("wolf_win_rate"), village_win_rate=est("village_win_rate"),
            wolf_survival=est("wolf_survival"), detection=est("detection"),
            suspicion_accuracy=est("suspicion_accuracy"), persuasion=est("persuasion"),
            default_rate=est("default_rate"),
        ))
    rows.sort(key=lambda r: r.rating.value or 0.0, reverse=True)
    return Leaderboard(
        games=len(games),
        decided_games=sum(g.metrics.winner is not None for g in games),
        wolf_wins=sum(g.metrics.winner is Team.WOLVES for g in games),
        village_wins=sum(g.metrics.winner is Team.VILLAGE for g in games),
        bootstrap_samples=samples,
        rows=rows,
    )
