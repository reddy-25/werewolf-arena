# Werewolf Arena

[![ci](https://github.com/reddy-25/werewolf-arena/actions/workflows/ci.yml/badge.svg)](https://github.com/reddy-25/werewolf-arena/actions/workflows/ci.yml)

LLM agents play full games of Werewolf against each other: a deterministic rules engine runs every game, and every
prompt, reply, token and dollar is logged. Seeded, role-balanced tournaments feed a leaderboard with bootstrap
confidence intervals, and every game can be replayed in the browser.

**Replays and leaderboard: https://reddy-25.github.io/werewolf-arena/**

```
 POST /games ─► GameService ─► GameWorker ─► GameRunner ──► Player (random | llm | human later)
                                                 │                 │
                                    GameEngine (pure, seeded)   ModelRouter ─► Ollama / LiteLLM gateway
                                    rules · state machine ·
                                    information hiding
                                                 │
                                   Postgres: games · players · events · model_calls
```

- **Engine**: plain Python, seeded and deterministic, and the only source of truth. It plays 7 players: 2 werewolves,
  a seer, a doctor and 3 villagers.
  - Night: wolf chat, then the kill, the seer's inspection and the doctor's protection.
  - Dawn.
  - Day: 2 discussion rounds, in a random order, with a word cap.
  - Vote: a tie eliminates nobody.
- **Information hiding**: each player's view and prompt is built only from the events it is allowed to see.
- **Actions**: agents act only through JSON-schema actions (`speak`, `vote`, `kill`, `inspect`, `protect`, `suspect`,
  plus private `notes`).
  - The engine validates every action.
  - An invalid action gets one retry with the error. After that, a logged safe default is used.
- **Persuasion**: before and after each speech, every living villager is privately polled: "who do you suspect most?".
  The swings are credited to the speaker.

The full HLD/LLD and the milestone plan are in [docs/DESIGN.md](docs/DESIGN.md).

## Run it

```bash
cp .env.example .env && docker compose up -d     # API on http://localhost:8201, docs at /docs
```

Local models come from the Ollama app on the host (`ollama pull qwen3:4b gemma3:4b`). Cloud models go through the LiteLLM
gateway: put the keys in `.env` and run `docker compose --profile litellm up -d`.

```bash
# start a game through the API
curl -s localhost:8201/games -H 'content-type: application/json' -d '{"seed": 7, "players": [
  {"kind":"llm","model":"ollama/qwen3:4b"},{"kind":"llm","model":"ollama/gemma3:4b"},
  {"kind":"llm","model":"ollama/qwen3:4b"},{"kind":"llm","model":"ollama/gemma3:4b"},
  {"kind":"llm","model":"ollama/qwen3:4b"},{"kind":"llm","model":"ollama/gemma3:4b"},
  {"kind":"llm","model":"ollama/qwen3:4b"}]}'
curl -s localhost:8201/games/<id>            # status, result, tokens, cost
curl -s localhost:8201/games/<id>/events     # full replay log

# or from the CLI (venv: python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]")
werewolf run --games 1 --players ollama/qwen3:4b,ollama/gemma3:4b --seed 1 --out logs/
werewolf run --games 200 --players random --memory          # engine-only, no database

# a seeded, role-balanced tournament; re-run the same command to resume, --max-games to run it in chunks
werewolf tournament --name demo --entrants ollama/qwen3:4b,ollama/gemma3:4b,random --games 12 --max-games 4
werewolf report --name demo --out bench/demo                 # leaderboard + cost report + replay logs
werewolf site --bench bench --out _site                      # the static replay site (what GitHub Pages serves)

# queue mode: the API only enqueues, worker processes claim games with SKIP LOCKED leases and resume by replay
WW_RUN_MODE=queue werewolf worker --slots 2
```

Play against the bots: open http://localhost:8201/play, choose the bots (`random` or a model id) and start. Your seat
talks to the server over a WebSocket (`/games/{id}/play`), and the engine treats your actions exactly like a model's.

Agents and budgets: an entrant can be `model#variant`, a model with a named prompt strategy (`strategist`, `evidence`),
so the leaderboard can compare prompts on one model. `--cost-cap 2.50` stops a tournament before its spend would
cross $2.50. Gateway model names and prices come from the same `infra/litellm.yaml` the LiteLLM gateway loads.

Rules are configurable per game and per tournament: `poll_mode` (`day_start` by default, `every_turn` for per-speech
persuasion swings, or `off`) and `reveal_on_death` (`all` by default, classic rules, or `votes_only`).

## Development

```bash
.venv/bin/ruff check app tests migrations && .venv/bin/mypy app && .venv/bin/pytest -q
WW_TEST_DATABASE_URL=postgresql+asyncpg://werewolf:werewolf@localhost:8232/werewolf_test .venv/bin/pytest -q  # + Postgres test
```

Layout:
- `app/domain`: the engine, rules, roles, actions, views and metrics. It is pure and does no I/O.
- `app/services`: the runner, the workers, the players (random, LLM, human) and the prompts.
- `app/repositories`: the storage protocols, with Postgres and in-memory implementations.
- `app/llm`: the provider adapter.
- `app/site`: the static replay viewer and its builder; `app/web`: the play page.
- `app/controllers` and `app/models`: the API and its schemas.
- `app/core`: config, logging, telemetry and DI.

## Status

Milestone 1 is in place:
- the engine, with tests
- the LLM player
- Postgres, the API and the CLI
- Docker and CI
- a first local smoke game

First smoke game (seed 1). The 7 seats alternated between `ollama/qwen3:4b` and `ollama/gemma3:4b` on an M3 Pro, with
2 rounds, a 60-word cap and polls on. The wolves won on day 2. The game took:
- 81 model calls: 52 of them were persuasion polls
- 71.8k prompt tokens and 3.2k completion tokens
- 180 s of wall time
- $0 in cost

There were no invalid or defaulted actions. The log, without prompts, is in
[examples/smoke-game-seed1.json](examples/smoke-game-seed1.json). At 4B, the models play legally but not well: wolves
claim the doctor's protection, and the village voted out its own seer.

Next are seeded, resumable tournaments with role balancing, and the leaderboard with confidence intervals. After that
comes the static replay viewer on GitHub Pages. There are no leaderboard numbers yet. When they come, they will come only
from logged tournaments, with the models, game count and CIs stated.
