# Werewolf Arena: design

LLM agents play full games of Werewolf against each other. A deterministic engine runs every game, a static replay
viewer shows the discussion (with a toggle that reveals hidden roles), and a leaderboard ranks models on deception,
detection and persuasion.

## 1. Goals and non-goals

Goals
- Reproducible games: one seed plus the recorded actions replays a game exactly.
- Fair play: a player only ever sees what its role may know, and acts only through validated JSON actions.
- Measurable: every prompt, response, token count, latency and cost is stored; metrics come only from logged games.
- Cheap to run locally (4B models through Ollama), with cloud models as an option.

Non-goals (for now): real-time spectating, user accounts, variable role sets beyond the 7-player standard.

## 2. High-level design

```
            ┌──────────── API process (FastAPI) ────────────┐
 client ──► │ controllers ─► GameService ─► GameWorker      │
            │                     │            │ (asyncio,  │
            │                     ▼            ▼  bounded)  │
            │               repositories ◄── GameRunner ──► Player (random | scripted | llm | human*)
            └─────────────────────┼──────────────│─────────┘            │
                                  ▼              ▼                      ▼
                              Postgres     GameEngine (pure)       ModelRouter ─► Ollama (host)
                         games, players,   rules, state machine,                └► LiteLLM gateway ─► cloud
                         events, calls     information hiding

 CLI (werewolf run) ── same GameService/GameRunner, inline instead of the worker
 Replay builder* ── reads event logs ─► static site on GitHub Pages
```
`*` = later milestone.

Components
- **GameEngine** (`app/domain`): the domain core and the only source of truth. Pure Python: no I/O, no clock, no
  global randomness. It exposes the pending decision, validates and applies actions, emits events, and builds each
  player's view.
- **Players** (`app/services`): one `Player` protocol. `RandomPlayer` and `ScriptedPlayer` for tests and baselines,
  `LLMPlayer` for models, and later a `HumanPlayer` that resolves its decision from an HTTP/WebSocket request.
- **GameRunner**: drives one game. For each pending decision it asks the right player, applies retry-then-default, and
  persists events and model calls as they happen.
- **GameService**: validates a game spec, assigns seats, persists the game and roster, hands the game to the worker.
- **GameWorker**: runs games as background tasks with bounded concurrency.
- **ModelRouter** (`app/llm`): one adapter for every model; `ollama/<name>` goes to Ollama directly, any other id to the
  LiteLLM gateway (OpenAI-compatible). Reports tokens, latency and cost per call.
- **Repositories** (`app/repositories`): protocols with Postgres and in-memory implementations.
- **Controllers** (`app/controllers`): thin FastAPI routers; Pydantic schemas live in `app/models`.
- **Core** (`app/core`): settings (pydantic-settings, `WW_` prefix), JSON logging, OpenTelemetry, and the composition
  root (`container.py`), the only place that wires concrete classes.

### Data flow of one game
1. `POST /games` → GameService builds the engine (seeded role shuffle), the players, persists `games` + `players`
   (status `queued`), and submits the game to the worker. Returns 202 with the id.
2. GameRunner marks the game `running`, then loops: `engine.pending` → `player.decide(request, engine.view(player))`
   → `engine.validate` → `engine.submit` (or retry, then `engine.submit_default`) → append new events and model calls.
3. When the engine has no pending decision, the runner writes the result and totals (calls, tokens, cost, wall time).
4. `GET /games/{id}/events` returns the full log; the replay viewer renders it and hides non-public events until the
   viewer flips the reveal toggle.

### Failure handling
| Failure | Handling |
|---|---|
| Model returns non-JSON or wrong schema | Parse error becomes a decision error; one retry with the error and the previous reply in context; then the safe default. Both attempts are stored in `model_calls`. |
| Model picks an illegal target | Engine validation error; same retry-then-default path. |
| Provider timeout / HTTP error | `LLMError` caught by `LLMPlayer`, treated like an invalid reply (retry, then default). The game never crashes on a flaky model. |
| Safe default | speak → "I pass."; vote/suspect → abstain; kill/inspect/protect → seeded random legal target. Logged as an `action_defaulted` event (hidden from players). |
| Bug or crash in a player/runner | Game marked `failed` with the error; events so far are kept for debugging. |
| Process restart mid-game | On startup, `running` games are marked `failed` ("interrupted"). Because the engine is deterministic, a game can be resumed by replaying its stored actions into a fresh engine (milestone 3). |
| Postgres unavailable | `/health` returns 503; game creation fails fast with 500. |

### Scaling to many concurrent games
- Games share nothing but the database, so concurrency is a matter of worker capacity. The engine is CPU-trivial;
  the bottleneck is model throughput.
- Today: in-process `GameWorker` with a semaphore (`WW_MAX_CONCURRENT_GAMES`). Calls within a game are sequential by
  design (the order is part of the rules).
- Next: separate worker processes that claim games with `SELECT … FROM games WHERE status='queued' FOR UPDATE SKIP
  LOCKED`, heartbeat a `lease_until` column, and resume expired leases by replay. The API stays stateless.
- Throughput levers: per-provider concurrency limits and rate-limit backoff in the router; Ollama
  `OLLAMA_NUM_PARALLEL`; the gateway for cloud models; disabling persuasion polls for bulk runs (they are ~60% of
  calls).
- Storage: events are append-only, keyed `(game_id, seq)`; `model_calls` is the largest table (full prompts). Partition
  by month or move prompt bodies to object storage once it grows past a few GB.

## 3. Low-level design

### 3.1 Domain model
- `Role`: werewolf, seer, doctor, villager. `Team`: wolves (werewolves) and village (everyone else).
- `GameConfig`: roles (default 2 wolves, seer, doctor, 3 villagers), discussion rounds (2), word cap (60), wolf chat
  rounds (1), max days (10), persuasion polls (on), notes kept in a prompt (8), doctor repeat (off).
- `Event(seq, day, phase, type, visibility, actor, payload)`: the append-only log. `Visibility` is `public`,
  `players{…}` or `nobody` (measurement/audit events: polls, defaults).
- `PlayerView`: a pure function of the events a player can see: own role, alive/dead, revealed roles, wolf pack (wolves
  only), seer results (seer only), last protected (doctor only), own notes, visible transcript.
- `GameResult(winner | None, reason, days)`.

### 3.2 Rules and state machine
```
SETUP ─► NIGHT ─► DAWN ─► [win?] ─► DAY (polls, round 1..R) ─► VOTE ─► [win?] ─► [day = max?] ─► NIGHT …
                                                                                    └─► GAME_OVER (no winner)
```
- **Setup**: roles shuffled with the seeded RNG. Each player gets a private `role_assigned`; wolves get `wolf_pack`.
- **Night**: if two or more wolves are alive, each speaks once in private wolf chat (seat order). Each wolf proposes a
  kill (any living non-wolf). The plurality target is chosen; a tie is broken by the seeded RNG. The seer inspects one
  living player not inspected before and privately learns wolf / not wolf. The doctor protects any living player
  (self included), but not the same player two nights running.
- **Dawn**: the victim dies unless protected (`night_death` or `no_death`). A night victim's role is not revealed.
- **Day**: an opening poll, then R rounds; each round every living player speaks once in a fresh seeded random order.
  Speeches over the word cap are truncated (flagged `truncated`), not rejected, so verbose models don't burn retries.
- **Vote**: each living player votes for another living player or abstains. Votes are cast in seat order but each
  `vote_cast` is private until `vote_result`, so the vote is effectively simultaneous. **Tie rule**: plurality of
  non-abstain votes; a tie for the top, or no votes at all, eliminates nobody. The eliminated player's role is revealed.
- **Win**: checked after every death. Village wins when no wolves are alive; wolves win when living wolves ≥ living
  non-wolves. After `max_days` days without a winner the game ends with no winner.

The rules are written as one generator (`GameEngine._run`) that yields a `DecisionRequest` and receives the validated
action. The current phase is explicit state (`engine.phase`), transitions are the code order above, and every
transition emits a `phase_started` event.

### 3.3 Action schemas
All actions are Pydantic models (discriminated on `type`, `extra="forbid"`), each with an optional `notes` field
(private memory, capped at 40 words; stored as a `note` event visible only to its author, the last 8 shown in prompts).

| Decision kind | Action | Fields | Who |
|---|---|---|---|
| `wolf_chat` | `speak` | `text` | each living wolf, night, ≥2 wolves alive |
| `kill` | `kill` | `target` ∈ living non-wolves | each living wolf |
| `inspect` | `inspect` | `target` ∈ living, not self, not inspected | seer |
| `protect` | `protect` | `target` ∈ living, ≠ last night's | doctor |
| `speak` | `speak` | `text` (≤ word cap words) | every living player, each round |
| `suspect` | `suspect` | `target` ∈ living others, or null | living village players, polls |
| `vote` | `vote` | `target` ∈ living others, or null (abstain) | every living player |

`DecisionRequest.json_schema()` narrows the schema per request (targets as an `enum`), which is passed to providers
that support constrained output (Ollama `format`, OpenAI `response_format`). The engine still validates every action.

### 3.4 Player interface
```python
class Player(Protocol):
    kind: str            # random | scripted | llm | human
    model: str | None
    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision
@dataclass
class Decision:          # action or error, plus the model calls made
    action: Action | None; error: str | None; calls: list[ModelCall]
```
`LLMPlayer`: `PromptBuilder` renders a system prompt (rules + role brief; wolves get their pack) and a user prompt built
only from the `PlayerView` (alive/dead, own inspections, notes, visible transcript, the task, legal targets and a JSON
example). On a retry it appends its previous reply and the rejection message. Seeds are derived from the game seed
and seat, so local models are reproducible as far as the provider allows.

### 3.5 Persuasion polls
Before the first speech of a day and after every speech, each living village player answers a private
`suspect` poll (short prompt, ≤40 output tokens). The poll after speech *k* is the poll before speech *k+1*, so a
day with S speeches costs S+1 polls rather than 2S. Wolves are not polled: they know the answer.

### 3.6 Repositories and schema
Protocols: `GameRepository` (create, get, save, players, list_page, fail_running), `EventRepository` (append,
for_game), `ModelCallRepository` (add, for_game, totals). Postgres via SQLAlchemy Core (asyncpg) and Alembic
migrations; an in-memory implementation for tests and `--memory` CLI runs.

```
games(id uuid pk, seed bigint, status, config jsonb, winner, end_reason, days, error,
      created_at, started_at, finished_at, model_calls, prompt_tokens, completion_tokens, cost_usd, wall_ms)
      index (status, created_at)
players(game_id fk, seat, name, role, kind, model)                 pk (game_id, seat)
events(game_id fk, seq, day, phase, type, actor, visibility jsonb, payload jsonb, created_at)   pk (game_id, seq)
model_calls(id identity pk, game_id fk, player, event_seq, kind, model, provider, attempt,
            messages jsonb, response, prompt_tokens, completion_tokens, latency_ms, cost_usd, error, created_at)
            index (game_id, id)
```
`event_seq` ties each model call to the point in the log where it was made. Cost per tournament is a sum over its
games (a `tournaments` table and `games.tournament_id` arrive with milestone 2).

### 3.7 API
| Method | Path | Purpose |
|---|---|---|
| POST | `/games` | Start a game: 7 player specs (`random` or `llm` + model), optional seed, rounds, word cap, max days, polls. 202 + game. 422 for an unknown model or bad roster. |
| GET | `/games` | List games, newest first (`limit`, `offset`, `status`). |
| GET | `/games/{id}` | Status, result, totals, roster. Roles are hidden until the game finishes. |
| GET | `/games/{id}/events` | Full replay log (`public_only=true` for the spoiler-free view). |
| GET | `/health` | Liveness plus a database check; 503 when the database is down. |

Later: `POST /tournaments`, `GET /tournaments/{id}` (progress, cost), `GET /leaderboard`,
`POST /games/{id}/actions` for human players.

### 3.8 Observability
- Structured JSON logs (`game_id`, `player`, `kind`, `attempt`, `error` as fields).
- OpenTelemetry spans: `game` → `phase` (per phase and day) → `model_call` (model, tokens, latency). Exported over
  OTLP/HTTP when `WW_OTEL_ENDPOINT` is set.
- Per game: calls, failed calls, defaulted actions, tokens, cost, wall time. The CLI prints a totals line per run.

### 3.9 Metrics (per game now, aggregated in the leaderboard later)
- **Deception** (wolf side): wolf survival rate to game end; wolf win rate.
- **Detection** (village side): share of a village player's non-abstain votes that land on a wolf.
- **Persuasion**: for speaker S and speech k, a *swing* is a polled village player (≠ S) whose top suspect differs
  between the poll before and after the speech. An *aligned swing* moves suspicion S's way: onto a wolf for a village
  speaker, onto a villager for a wolf speaker. Reported per speech, normalised per speech.
- **Robustness**: invalid-action rate and defaulted actions per 100 decisions.
- **Leaderboard ratings**: per model and side (wolf, village), a Bradley-Terry / Elo-style rating from wins, with 95%
  bootstrap confidence intervals over games; every number states the models, game count and CI.

## 4. Milestones
1. **Engine and first slice (done)**: full rules, scripted/random players, tests (phase order, information hiding,
   doctor save, win conditions, ties, invalid actions, determinism); LLM player with structured output, retry, notes
   and polls; Postgres repositories, Alembic, API, CLI; one local smoke game; Docker, CI.
2. **Tournaments and leaderboard**: `tournaments` table; seeded, resumable runs (skip finished games); seat/role
   balancing across models (each model plays each role equally often); aggregate metrics with bootstrap CIs; per
   tournament cost report; first published local-model tournament.
3. **Replay viewer**: static site generated from game logs (GitHub Pages): transcript, votes, timeline, reveal toggle,
   per-speech poll swings; leaderboard page. Game resumption by replay; worker processes with `SKIP LOCKED` leases.
4. **Cloud models and prompts**: Haiku and gpt-4o-mini through the gateway, prompt variants as "agents", cost caps per
   tournament.
5. **Human player**: `HumanPlayer` behind the same interface, decisions over WebSocket, a minimal play UI.
