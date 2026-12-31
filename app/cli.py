"""Command line entry points.

    werewolf run --games 3 --players ollama/qwen3:4b,ollama/gemma3:4b --seed 7 --out logs/
    werewolf run --games 100 --players random --memory
    werewolf tournament --name m2-local --entrants ollama/qwen3:4b,ollama/gemma3:4b,random --games 18 --max-games 4
    werewolf report --name m2-local --out bench/m2-local
    WW_RUN_MODE=queue werewolf worker --slots 2
    werewolf site --bench bench --out _site

`run` cycles --players over the 7 seats and rotates the seats by one per game. `tournament` creates a tournament on
the first call and resumes it on later calls with the same name (finished games are skipped), so a long tournament can
run in chunks. `report` writes the leaderboard and cost report (JSON + Markdown) and one replay log per game.
"""

import argparse
import asyncio
import json
import os
import signal
import socket
import sys
import uuid
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.container import Container, build_container
from app.core.logs import configure_logging
from app.domain.config import GameConfig, PollMode, RevealOnDeath
from app.domain.metrics import compute_metrics
from app.domain.roles import STANDARD_SEVEN
from app.repositories.records import GameRecord
from app.services.games import GameSpec
from app.services.players import PlayerSpec, parse_entrant
from app.services.report_markdown import render_markdown
from app.services.tournaments import TournamentSpec
from app.site.build import build_site


def roster(entries: list[str], rotation: int) -> list[PlayerSpec]:
    seats = len(STANDARD_SEVEN)
    specs = [parse_entrant(e) for e in entries]
    cycled = [specs[i % len(specs)] for i in range(seats)]
    k = rotation % seats
    return cycled[k:] + cycled[:k]


def _config(args: argparse.Namespace) -> GameConfig:
    return GameConfig(discussion_rounds=args.rounds, word_cap=args.word_cap, max_days=args.max_days,
                      poll_mode=PollMode(args.polls), reveal_on_death=RevealOnDeath(args.reveal))


async def _summary(container: Container, game: GameRecord) -> dict[str, Any]:
    events = await container.games.events(game.id)
    players = await container.games.players(game.id)
    calls = await container.games.model_calls(game.id)
    summary: dict[str, Any] = {
        "game_id": str(game.id), "seed": game.seed, "status": game.status.value, "winner": game.winner,
        "days": game.days, "events": len(events), "model_calls": game.model_calls,
        "failed_calls": sum(c["error"] is not None for c in calls),
        "defaulted_actions": sum(e["type"] == "action_defaulted" for e in events),
        "prompt_tokens": game.prompt_tokens, "completion_tokens": game.completion_tokens,
        "cost_usd": round(game.cost_usd, 6), "wall_s": round(game.wall_ms / 1000, 1),
        "roles": {p.name: f"{p.role} ({p.model or p.kind})" for p in players},
    }
    if game.tournament_index is not None:
        summary["tournament_index"] = game.tournament_index
    if game.status.value == "finished":
        m = compute_metrics(events)
        summary["swings"] = {p: (pm.swings, pm.aligned_swings) for p, pm in m.players.items() if pm.swings}
    return summary


async def cmd_run(container: Container, args: argparse.Namespace) -> int:
    config = _config(args)
    entries = [e.strip() for e in args.players.split(",") if e.strip()]
    out = Path(args.out) if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    totals = {"games": 0, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "wall_s": 0.0}
    for i in range(args.games):
        game = await container.games.run_inline(GameSpec(roster(entries, i), args.seed + i, config))
        summary = await _summary(container, game)
        print(json.dumps(summary), flush=True)
        if out:
            log = {"game": summary, "config": game.config, "events": await container.games.events(game.id),
                   "model_calls": await container.games.model_calls(game.id)}
            (out / f"game-{game.seed}-{str(game.id)[:8]}.json").write_text(json.dumps(log, indent=1, default=str))
        totals["games"] += 1
        totals["calls"] += game.model_calls
        totals["prompt_tokens"] += game.prompt_tokens
        totals["completion_tokens"] += game.completion_tokens
        totals["cost_usd"] += game.cost_usd
        totals["wall_s"] += game.wall_ms / 1000
    print(json.dumps({"total": {k: round(v, 4) if isinstance(v, float) else v for k, v in totals.items()}}))
    return 0


async def cmd_tournament(container: Container, args: argparse.Namespace) -> int:
    service = container.tournaments
    t = await service.get_by_name(args.name)
    if t is None:
        if not args.entrants:
            print(f"tournament '{args.name}' does not exist; pass --entrants and --games to create it", file=sys.stderr)
            return 2
        entrants = [e.strip() for e in args.entrants.split(",") if e.strip()]
        t = await service.create(TournamentSpec(args.name, entrants, args.games, args.seed, _config(args),
                                                args.cost_cap))
        print(json.dumps({"created": t.name, "id": str(t.id), "games": t.games, "entrants": entrants}), flush=True)

    finished: list[GameRecord] = []
    progress = await service.run(t.id, args.max_games, on_game=finished.append)
    for game in finished:
        print(json.dumps(await _summary(container, game)), flush=True)
    print(json.dumps({"tournament": t.name, "finished": progress.finished, "remaining": progress.remaining,
                      "failed_attempts": progress.failed, "ran_now": progress.ran_now,
                      "spent_usd": round(progress.spent_usd, 6),
                      "status": progress.tournament.status.value}), flush=True)
    return 0


async def cmd_report(container: Container, args: argparse.Namespace) -> int:
    t = await container.tournaments.get_by_name(args.name)
    if t is None:
        print(f"tournament '{args.name}' does not exist", file=sys.stderr)
        return 2
    report = (await container.tournaments.report(t.id, args.bootstrap)).to_dict()
    out = Path(args.out)
    (out / "games").mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1))
    (out / "leaderboard.md").write_text(render_markdown(report))
    for g in report["games"]:
        exported = await container.games.export(uuid.UUID(g["game_id"]))
        path = out / "games" / f"game-{g['index']:03d}.json"
        path.write_text(json.dumps(exported, separators=(",", ":"), default=str))
    print(render_markdown(report))
    return 0


async def cmd_worker(container: Container, args: argparse.Namespace) -> int:
    owner = args.owner or f"{socket.gethostname()}-{os.getpid()}"
    worker = container.queue_worker(owner)
    if args.drain:
        print(json.dumps({"worker": owner, "played": await worker.drain()}))
        return 0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await worker.run_forever(args.slots, stop)
    return 0


def cmd_site(args: argparse.Namespace) -> int:
    index = build_site(Path(args.bench), Path(args.out))
    print(json.dumps({"out": args.out, "tournaments": [t["name"] for t in index["tournaments"]]}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="werewolf")
    sub = parser.add_subparsers(dest="command", required=True)

    def rules(p: argparse.ArgumentParser) -> None:
        p.add_argument("--seed", type=int, default=1)
        p.add_argument("--rounds", type=int, default=2)
        p.add_argument("--word-cap", type=int, default=60)
        p.add_argument("--max-days", type=int, default=10)
        p.add_argument("--polls", choices=[m.value for m in PollMode], default=PollMode.DAY_START.value)
        p.add_argument("--reveal", choices=[m.value for m in RevealOnDeath], default=RevealOnDeath.ALL.value)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--memory", action="store_true", help="in-memory storage instead of Postgres")
        p.add_argument("--log-level")

    r = sub.add_parser("run", help="run N games")
    r.add_argument("--games", type=int, default=1)
    r.add_argument("--players", default="random", help="comma-separated: random or model ids, cycled over 7 seats")
    r.add_argument("--out", help="directory for full JSON game logs")
    rules(r)
    common(r)

    t = sub.add_parser("tournament", help="create or resume a tournament")
    t.add_argument("--name", required=True)
    t.add_argument("--entrants", help="comma-separated agents: random, a model id, or model#variant (only when creating)")
    t.add_argument("--games", type=int, default=12)
    t.add_argument("--max-games", type=int, help="play at most this many games now, then stop (resume later)")
    t.add_argument("--cost-cap", type=float, help="USD cap for the whole tournament (only when creating)")
    rules(t)
    common(t)

    rep = sub.add_parser("report", help="leaderboard + cost report + replay logs for a tournament")
    rep.add_argument("--name", required=True)
    rep.add_argument("--out", required=True)
    rep.add_argument("--bootstrap", type=int, default=1000)
    common(rep)

    w = sub.add_parser("worker", help="claim queued games from Postgres and play them (queue mode)")
    w.add_argument("--slots", type=int, default=1, help="games played at once by this process")
    w.add_argument("--owner", help="lease owner id (default host-pid)")
    w.add_argument("--drain", action="store_true", help="play until the queue is empty, then exit")
    common(w)

    site = sub.add_parser("site", help="build the static replay site from bench/ exports (no database needed)")
    site.add_argument("--bench", default="bench")
    site.add_argument("--out", default="_site")

    args = parser.parse_args(argv)
    if args.command == "site":
        return cmd_site(args)
    return asyncio.run(_main(args))


async def _main(args: argparse.Namespace) -> int:
    settings = Settings(instance_id=f"cli-{socket.gethostname()}-{os.getpid()}")
    configure_logging(args.log_level or settings.log_level, as_json=False)
    container = build_container(settings, in_memory=args.memory)
    commands = {"run": cmd_run, "tournament": cmd_tournament, "report": cmd_report, "worker": cmd_worker}
    try:
        return await commands[args.command](container, args)
    finally:
        await container.aclose()


if __name__ == "__main__":
    sys.exit(main())
