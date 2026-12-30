"""Run N games from the command line.

    werewolf run --games 3 --players ollama/qwen3:4b,ollama/gemma3:4b --seed 7 --out logs/
    werewolf run --games 100 --players random --memory

--players takes up to 7 entries ("random" or a model id) and cycles them over the seats; each game rotates the
seats by one so models meet every role over a series.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.container import build_container
from app.core.logs import configure_logging
from app.domain.config import GameConfig
from app.domain.metrics import compute_metrics
from app.domain.roles import STANDARD_SEVEN
from app.services.games import GameSpec
from app.services.players import PlayerSpec


def roster(entries: list[str], rotation: int) -> list[PlayerSpec]:
    seats = len(STANDARD_SEVEN)
    specs = [PlayerSpec("random") if e == "random" else PlayerSpec("llm", e) for e in entries]
    cycled = [specs[i % len(specs)] for i in range(seats)]
    k = rotation % seats
    return cycled[k:] + cycled[:k]


async def run(args: argparse.Namespace) -> int:
    settings = Settings()
    configure_logging(args.log_level or settings.log_level, as_json=False)
    container = build_container(settings, in_memory=args.memory)
    config = GameConfig(discussion_rounds=args.rounds, word_cap=args.word_cap, persuasion_polls=not args.no_polls,
                        max_days=args.max_days)
    entries = [e.strip() for e in args.players.split(",") if e.strip()]
    out = Path(args.out) if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    totals = {"games": 0, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "wall_s": 0.0}
    try:
        for i in range(args.games):
            spec = GameSpec(roster(entries, i), args.seed + i, config)
            game = await container.games.run_inline(spec)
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
            if game.status.value == "finished":
                m = compute_metrics(events)
                summary["swings"] = {p: (pm.swings, pm.aligned_swings) for p, pm in m.players.items() if pm.swings}
            print(json.dumps(summary), flush=True)
            if out:
                log = {"game": summary, "config": game.config, "events": events, "model_calls": calls}
                (out / f"game-{game.seed}-{str(game.id)[:8]}.json").write_text(json.dumps(log, indent=1, default=str))
            totals["games"] += 1
            totals["calls"] += game.model_calls
            totals["prompt_tokens"] += game.prompt_tokens
            totals["completion_tokens"] += game.completion_tokens
            totals["cost_usd"] += game.cost_usd
            totals["wall_s"] += game.wall_ms / 1000
        print(json.dumps({"total": {k: round(v, 4) if isinstance(v, float) else v for k, v in totals.items()}}))
    finally:
        await container.aclose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="werewolf")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run N games")
    r.add_argument("--games", type=int, default=1)
    r.add_argument("--players", default="random", help="comma-separated: random or model ids, cycled over 7 seats")
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--rounds", type=int, default=2)
    r.add_argument("--word-cap", type=int, default=60)
    r.add_argument("--max-days", type=int, default=10)
    r.add_argument("--no-polls", action="store_true", help="skip persuasion polls (far fewer model calls)")
    r.add_argument("--memory", action="store_true", help="in-memory storage instead of Postgres")
    r.add_argument("--out", help="directory for full JSON game logs")
    r.add_argument("--log-level")
    args = parser.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
