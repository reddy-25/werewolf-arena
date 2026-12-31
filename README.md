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

Every model call goes through one OpenAI-compatible gateway: by default a LiteLLM gateway on the host at
`http://localhost:8090/v1` that serves local Ollama models and hosted free tiers under short names (`local-qwen3-4b`,
`gpt-oss-20b`, `llama-3.3-70b`, `mistral-small-3.1`, ...). Set `WW_LLM_API_KEY` to its key; the accepted names (and
list-price equivalents for cost caps) are in [infra/models.yaml](infra/models.yaml). Any other OpenAI-compatible server
works too: set `WW_LLM_BASE_URL` (including `/v1`) and list its model names there.

```bash
# start a game through the API
curl -s localhost:8201/games -H 'content-type: application/json' -d '{"seed": 7, "players": [
  {"kind":"llm","model":"gpt-oss-20b"},{"kind":"llm","model":"llama-3.3-70b"},
  {"kind":"llm","model":"gpt-oss-20b"},{"kind":"llm","model":"llama-3.3-70b"},
  {"kind":"random"},{"kind":"random"},{"kind":"random"}]}'
curl -s localhost:8201/games/<id>            # status, result, tokens, cost
curl -s localhost:8201/games/<id>/events     # full replay log

# or from the CLI (venv: python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]")
export WW_LLM_API_KEY=...                                   # the gateway key; keep it out of tracked files
werewolf run --games 1 --players local-qwen3-4b,gpt-oss-20b --seed 1 --out logs/
werewolf run --games 200 --players random --memory          # engine-only, no database

# a seeded, role-balanced tournament; re-run the same command to resume, --max-games to run it in chunks
werewolf tournament --name demo --entrants gpt-oss-20b,llama-3.3-70b,random --games 8 --max-games 4 --cost-cap 0.50
werewolf report --name demo --out bench/demo                 # leaderboard + cost report + replay logs
werewolf site --bench bench --out _site                      # the static replay site (what GitHub Pages serves)

# queue mode: the API only enqueues, worker processes claim games with SKIP LOCKED leases and resume by replay
WW_RUN_MODE=queue werewolf worker --slots 2
```

Play against the bots: open http://localhost:8201/play, choose the bots (`random` or a model id) and start. Your seat
talks to the server over a WebSocket (`/games/{id}/play`), and the engine treats your actions exactly like a model's.

Agents and budgets: an entrant can be `model#variant`, a model with a named prompt strategy (`strategist`, `evidence`),
so the leaderboard can compare prompts on one model. `--cost-cap 2.50` stops a tournament before its spend would
cross $2.50. Every model call records the provider and upstream model that served it (a Groq model that fell back to
Cloudflare shows as such), and the cost report lists them per entrant.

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

## Results

### First local tournament: `m2-local` ([full report](bench/m2-local/leaderboard.md), [replays](https://reddy-25.github.io/werewolf-arena/))

20 games on a MacBook Pro M3 Pro (18 GB) with Ollama. The 4 entrants are `qwen3:4b`, `gemma3:4b`, `qwen3-vl:4b` and a
`random` baseline. Roles are balanced: each entrant played 10 wolf seats and 25 village seats. The rules were the
defaults: `poll_mode=day_start` and `reveal_on_death=all`. The wolves won 14 games and the village won 6. Intervals are
95% bootstrap CIs over games.

| Entrant | Rating | Win rate as wolf | Win rate as village | Village vote accuracy | Defaulted actions |
|---|---|---|---|---|---|
| `qwen3-vl:4b` | 1873 [1341, 2186] | 80% [54, 100] | 32% [11, 54] | 67% [48, 83] | 0% |
| `qwen3:4b` | 1616 [1007, 2008] | 60% [27, 90] | 32% [12, 54] | 68% [48, 82] | 0% |
| `gemma3:4b` | 1436 [1008, 2072] | 80% [50, 100] | 32% [11, 54] | 50% [20, 74] | 13% [11, 16] |
| `random` | 1075 [822, 1508] | 60% [27, 91] | 24% [8, 43] | 32% [17, 50] | 0% |

What 20 games can and cannot say:
- The rating intervals all overlap, so this run does not separate the three models from each other.
- What it does show:
  - The models vote for real wolves about twice as often as random does (67-68% against 32%, for the two Qwen models).
  - `gemma3:4b` often fails the JSON format: it closes strings with a curly quote. Over the run it had 83 failed calls,
    48 retries and 13% of its decisions defaulted.
- Cost:
  - 806 model calls, 873k prompt tokens and 57k completion tokens, $0, 91 min in total (274 s per game).
  - Most of the time went to Ollama swapping models: only one 4B model fits next to everything else in memory.
  - Polling once per day (`day_start`) instead of after every speech saved 58% of the calls. The same games with
    `every_turn` polls would have needed 1,932 calls.

### Prompt variants as agents: `m4-agents-gw` ([full report](bench/m4-agents-gw/leaderboard.md))

12 games, one model (`local-qwen3-4b`, Ollama behind the shared gateway) with three system prompts: `baseline`,
`strategist`, `evidence`. Wolves won 7, village 5.

| Agent | Rating | Win rate | Village vote accuracy | Village suspicion accuracy |
|---|---|---|---|---|
| `local-qwen3-4b#evidence` | 1627 [1118, 2167] | 50% [35, 67] | 73% [53, 88] | 65% [48, 81] |
| `local-qwen3-4b#strategist` | 1542 [1011, 2083] | 46% [31, 62] | 68% [45, 85] | 75% [53, 95] |
| `local-qwen3-4b` | 1330 [835, 1841] | 43% [26, 57] | 86% [71, 100] | 57% [37, 75] |

The intervals overlap: 12 games do not show that any prompt helps. 580 calls, $0, 226 s per game.

### Mixed providers: `m4-mixed` ([full report](bench/m4-mixed/leaderboard.md), partial)

`local-qwen3-4b` (Ollama), `gpt-oss-20b` (Groq), `llama-3.3-70b` and `mistral-small-3.1` (Cloudflare), all through the
gateway. 3 of 8 games finished before Cloudflare's daily free allowance ran out; the wolves won all 3, so there is no
ranking yet. The cost report shows which provider served each call: `gpt-oss-20b` went 40 times to Groq and 10 times to
its Cloudflare fallback when Groq's per-minute token cap was hit.

The first smoke game (milestone 1, seed 1, `every_turn` polls) is in [examples/smoke-game-seed1.json](examples/smoke-game-seed1.json).
It took 81 calls, and 52 of them were polls.

Milestones 1 to 5 are in place; [docs/PROGRESS.md](docs/PROGRESS.md) has the dated log, the numbers and the decisions.
Cloud models (Haiku, gpt-4o-mini) are wired through the gateway but have not been run: there are no API keys yet.
