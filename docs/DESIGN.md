# Werewolf Arena: design

LLM agents play full games of Werewolf against each other. A deterministic engine runs every game, a static replay
viewer shows the discussion (with a toggle that reveals hidden roles), and a leaderboard ranks models on deception,
detection and persuasion.

## 1. Goals and non-goals

Goals
- Reproducible games: one seed plus the recorded actions replays a game exactly.
- Fair play: a player only ever sees what its role may know, and acts only through validated JSON actions.
- Measurable: every prompt, response, token count, latency and cost is stored; metrics come only from logged games.
- No dependency on a single provider: every model call goes through one OpenAI-compatible gateway, so local 4B models
  (Ollama) and hosted free tiers (Groq, Cloudflare, Gemini, OpenRouter) are just model names.

Non-goals (for now): real-time spectating, user accounts, variable role sets beyond the 7-player standard.

## 2. High-level design

```
            ┌──────────── API process (FastAPI) ────────────┐
 client ──► │ controllers ─► GameService ─► GameWorker      │
            │                     │            │ (asyncio,  │
            │                     ▼            ▼  bounded)  │
            │               repositories ◄── GameRunner ──► Player (random | scripted | llm | human)
            └─────────────────────┼──────────────│─────────┘            │
                                  ▼              ▼                      ▼
                              Postgres     GameEngine (pure)       ModelRouter ─► gateway (OpenAI-compatible)
                         games, players,   rules, state machine,          shared LiteLLM :8090 ─► Ollama, Groq,
                         events, calls     information hiding             Cloudflare, Gemini, OpenRouter

 CLI (werewolf run) ── same GameService/GameRunner, inline instead of the worker
 werewolf worker (queue mode) ── claims queued games from Postgres (SKIP LOCKED leases), resumes by replay
 werewolf report / site ── tournament exports ─► static replay viewer + leaderboard on GitHub Pages
```
Human seats: GameRunner ──events──► HumanHub ──WebSocket /games/{id}/play──► browser (/play)

Components
- **GameEngine** (`app/domain`): the domain core and the only source of truth. Pure Python: no I/O, no clock, no
  global randomness. It exposes the pending decision, validates and applies actions, emits events, and builds each
  player's view.
- **Players** (`app/services`): one `Player` protocol. `RandomPlayer` and `ScriptedPlayer` for tests and baselines,
  `LLMPlayer` for models, and `HumanPlayer`, which sends the request over a WebSocket and waits for the human's action
  (§3.12).
- **GameRunner**: drives one game. For each pending decision it asks the right player, applies retry-then-default, and
  persists events and model calls as they happen.
- **GameService**: validates a game spec, assigns seats, persists the game and roster, hands the game to the worker.
- **GameWorker**: runs games as background tasks with bounded concurrency.
- **ModelRouter** (`app/llm`): one adapter for every model; `fake/<name>` goes to an in-process fake provider (tests
  and dry runs), every other id to the OpenAI-compatible gateway. Reports tokens, latency, cost, and the provider and
  upstream model that served each call. Accepted names, prices and per-model parallelism come from `infra/models.yaml`
  (§3.11).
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
| Process restart mid-game | The engine keeps an action log (`game_actions`, written before the events of each step). On startup, games this API process was running (owner tag `WW_INSTANCE_ID`, default `api`; CLI runs use `cli-<host>-<pid>` and are left alone) go back to `queued` and are resumed: a fresh engine with the same seed and seat roles replays the action log, its events are checked against the stored prefix, and play continues. Engine state is exact; player-side randomness restarts (a random bot's RNG, an LLM's per-call seed). |
| Worker process dies (queue mode) | Its lease (`games.lease_until`) stops being extended; after it expires another worker claims the game and resumes it by replay. A worker that finds its lease gone (`heartbeat` matches 0 rows) stops without touching the game. |
| Postgres unavailable | `/health` returns 503; game creation fails fast with 500. |

### Scaling to many concurrent games
- Games share nothing but the database, so concurrency is a matter of worker capacity. The engine is CPU-trivial;
  the bottleneck is model throughput.
- `WW_RUN_MODE=inline` (default): in-process `GameWorker` with a semaphore (`WW_MAX_CONCURRENT_GAMES`). Calls within a
  game are sequential by design (the order is part of the rules).
- `WW_RUN_MODE=queue`: the API only persists games as `queued`; `werewolf worker --slots N` processes claim them with one
  `UPDATE games SET status='running', lease_owner=…, lease_until=now+lease WHERE id = (SELECT id FROM games WHERE
  status='queued' OR (status='running' AND lease_until < now) ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
  RETURNING *`. Workers extend the lease every lease/3 while they play. The API stays stateless and capacity scales by
  adding worker processes.
- Throughput levers: per-model concurrency limits and rate-limit backoff in the router; Ollama
  `OLLAMA_NUM_PARALLEL`; spreading entrants over providers (each has its own rate-limit bucket); `poll_mode=day_start` (the default) instead of `every_turn`, since
  per-speech polls were 64% of the calls in the first smoke game.
- Storage: events are append-only, keyed `(game_id, seq)`; `model_calls` is the largest table (full prompts). Partition
  by month or move prompt bodies to object storage once it grows past a few GB.

## 3. Low-level design

### 3.1 Domain model
- `Role`: werewolf, seer, doctor, villager. `Team`: wolves (werewolves) and village (everyone else).
- `GameConfig`: roles (default 2 wolves, seer, doctor, 3 villagers), discussion rounds (2), word cap (60), wolf chat
  rounds (1), max days (10), `poll_mode` (`day_start`; `every_turn` or `off`), `reveal_on_death` (`all`;
  `votes_only`), notes kept in a prompt (8), doctor repeat (off).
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
- **Setup**: roles shuffled with the seeded RNG, or fixed per seat by the caller (tournaments balance roles). Each player
  gets a private `role_assigned`; wolves get `wolf_pack`.
- **Night**: if two or more wolves are alive, each speaks once in private wolf chat (seat order). Each wolf proposes a
  kill (any living non-wolf). The plurality target is chosen; a tie is broken by the seeded RNG. The seer inspects one
  living player not inspected before and privately learns wolf / not wolf. The doctor protects any living player
  (self included), but not the same player two nights running.
- **Dawn**: the victim dies unless protected (`night_death` or `no_death`). With `reveal_on_death=all` (the default,
  classic rules) the victim's role is announced; with `votes_only` it stays hidden and only vote eliminations reveal.
- **Day**: an opening poll (unless `poll_mode=off`), then R rounds; each round every living player speaks once in a fresh seeded random order.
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
as OpenAI `response_format` (LiteLLM translates it per provider, e.g. to Ollama `format`). The engine still validates every action.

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
Each living village player answers a private `suspect` poll (short prompt, ≤40 output tokens). Wolves are not polled:
they know the answer.
- `every_turn`: before the first speech of a day and after every speech. The poll after speech *k* is the poll before
  speech *k+1*, so a day with S speeches costs S+1 polls rather than 2S. Needed for per-speech persuasion swings.
- `day_start` (default): once at the start of each day. Measures suspicion accuracy (does the village suspect real
  wolves?) at a fraction of the calls; the cost report shows what `every_turn` would have cost for the same games.
- `off`: no polls.

### 3.6 Repositories and schema
Protocols: `GameRepository` (create, get, save, players, list_page, for_tournament, requeue_running, claim, heartbeat),
`EventRepository` (append, for_game), `ActionRepository` (append, for_game), `ModelCallRepository` (add, for_game,
totals, usage), `TournamentRepository` (create, get, get_by_name, save, list_all). Postgres via SQLAlchemy Core (asyncpg) and Alembic
migrations; an in-memory implementation for tests and `--memory` CLI runs.

```
games(id uuid pk, seed bigint, status, config jsonb, winner, end_reason, days, error,
      created_at, started_at, finished_at, model_calls, prompt_tokens, completion_tokens, cost_usd, wall_ms,
      tournament_id fk, tournament_index, lease_owner, lease_until)
      index (status, created_at), (tournament_id, tournament_index), (status, lease_until, created_at)
tournaments(id uuid pk, name unique, seed, games, status, spec jsonb, created_at, finished_at)
game_actions(game_id fk, idx, player, action jsonb, defaulted)        pk (game_id, idx); the replay log
players(game_id fk, seat, name, role, kind, model)                 pk (game_id, seat)
events(game_id fk, seq, day, phase, type, actor, visibility jsonb, payload jsonb, created_at)   pk (game_id, seq)
model_calls(id identity pk, game_id fk, player, event_seq, kind, model, provider, upstream, attempt,
            messages jsonb, response, prompt_tokens, completion_tokens, latency_ms, cost_usd, error, created_at)
            index (game_id, id)
```
`event_seq` ties each model call to the point in the log where it was made. Cost per tournament is a sum over its
games' model calls.

### 3.6a Tournaments
- Entrants are model ids or `random`. Game seed = tournament seed x 1000 + index.
- Balanced schedule (`app/domain/schedule.py`): the configured roles form slots; in game g, slot r is played by entrant
  (r + g) mod M, and the slots are then shuffled over the seats. Over any M consecutive games every entrant plays every
  slot once, so role counts are equal when the game count is a multiple of M, and the two wolves are always different
  entrants.
- Resumable: `run` plays the indices that have no finished game, in order; failed or interrupted indices are replayed
  from the same seed. `--max-games` runs a chunk and stops.
- Report: the leaderboard (§3.9) and a cost report (calls, retries, defaults, tokens, $, wall time, by model and by
  decision kind, and the every_turn counterfactual for day_start tournaments).

### 3.7 API
| Method | Path | Purpose |
|---|---|---|
| POST | `/games` | Start a game: 7 player specs (`random`, `human`, or `llm` + model [+ variant]), optional seed, rounds, word cap, max days, poll mode, reveal rule. 202 + game, plus a token per human seat. 422 for an unknown model or bad roster. |
| GET | `/games` | List games, newest first (`limit`, `offset`, `status`). |
| GET | `/games/{id}` | Status, result, totals, roster. Roles are hidden until the game finishes. |
| GET | `/games/{id}/events` | Full replay log (`public_only=true` for the spoiler-free view). |
| WS | `/games/{id}/play?seat=&token=` | A human seat: server sends `request` / `events` / `game_over` / `error`; client sends `{"type": "action", "request_id", "action"}`. |
| GET | `/play` | Minimal browser UI: you plus 6 bots. |
| POST | `/tournaments` | Create a tournament (name, entrants, games, seed, rules) and play it in the background. |
| GET | `/tournaments`, `/tournaments/{id}` | Progress: finished, remaining, failed attempts. |
| POST | `/tournaments/{id}/resume` | Continue an unfinished tournament. |
| GET | `/tournaments/{id}/report` | Leaderboard with 95% bootstrap CIs and the cost report. |
| GET | `/health` | Liveness plus a database check; 503 when the database is down. |

### 3.8 Observability
- Structured JSON logs (`game_id`, `player`, `kind`, `attempt`, `error` as fields).
- OpenTelemetry spans: `game` → `phase` (per phase and day) → `model_call` (model, tokens, latency). Exported over
  OTLP/HTTP when `WW_OTEL_ENDPOINT` is set.
- Per game: calls, failed calls, defaulted actions, tokens, cost, wall time. The CLI prints a totals line per run.

### 3.9 Metrics and leaderboard
- **Deception** (wolf side): wolf survival rate to game end; wolf win rate.
- **Detection** (village side): share of a village player's non-abstain votes that land on a wolf.
- **Persuasion**: for speaker S and speech k, a *swing* is a polled village player (≠ S) whose top suspect differs
  between the poll before and after the speech. An *aligned swing* moves suspicion S's way: onto a wolf for a village
  speaker, onto a villager for a wolf speaker. Reported per speech, normalised per speech.
- **Suspicion accuracy** (village side): share of a village player's poll answers that name a wolf (any poll mode).
- **Robustness**: defaulted actions per decision.
- **Rating**: one Bradley-Terry model over team results, P(wolves win) = sigmoid(h + mean wolf rating − mean village
  rating), fitted by gradient ascent with a small L2 prior and shown on an Elo-like scale (1500 + r·400/ln 10). Games
  with no winner are left out. Per-side performance is reported as win rate as wolf / as village.
- **Intervals**: every leaderboard number has a 95% bootstrap CI; the unit of resampling is the whole game (players in
  a game are not independent). Every published number states the models, the game count and the CI.

### 3.10 Replay viewer
`werewolf report` writes `bench/<tournament>/report.json`, `leaderboard.md` and one replay log per game (events and
roster, no prompts). `werewolf site` copies a static viewer (`app/site/static`: plain HTML, CSS and JS, no build step)
plus those files into `_site/`; `.github/workflows/pages.yml` does the same on every push that touches `bench/` and
publishes it to GitHub Pages. The leaderboard page shows each tournament's table with CIs, the cost line and the
games; the replay page shows the seats, a timeline, the transcript and votes, and a reveal toggle for roles, wolf
chat, night actions, private polls, notes and defaults. With `every_turn` polls each speech shows its swings.

### 3.11 Gateway, agents and cost caps
- **One model path**: players reach every model through one OpenAI-compatible endpoint, `WW_LLM_BASE_URL` (the API root
  including `/v1`) with `WW_LLM_API_KEY` as a Bearer token. The default is the shared LiteLLM gateway on the host
  (`http://localhost:8090/v1`, `http://host.docker.internal:8090/v1` from the app container), which serves local
  Ollama models and hosted free tiers under short names (`local-qwen3-4b`, `gpt-oss-20b`, `llama-3.3-70b`, ...). The
  client is generic: a hosted provider's own `/v1`, or Ollama's `http://localhost:11434/v1`, works the same way. There
  is no direct Ollama path any more: one path means one retry policy, one cost rule and one place to record who served
  a call.
- **Why the shared gateway, not our own**: until M4 the compose file had an optional `litellm` profile with its own
  config (`infra/litellm.yaml`, port 8240). It is retired. The shared gateway already holds every provider key (read
  from the macOS Keychain at start, never on disk), the Groq -> Cloudflare fallbacks and the retry policy, and serves
  every personal project; a second gateway would duplicate keys and drift from it. A self-contained setup needs no
  second gateway either: point `WW_LLM_BASE_URL` at any OpenAI-compatible server and list its names.
- **Model catalog** (`infra/models.yaml`, `WW_LLM_MODELS_FILE`): the accepted names (a typo is a 422 at creation, not a
  failed game; an empty setting accepts any name), and per model an optional price (`input_per_mtok`,
  `output_per_mtok`), `max_parallel` (concurrent calls per model in the router) and `params` (extra request fields, e.g.
  `reasoning_effort: low` for gpt-oss so reasoning does not eat the token budget). Prices are list-price equivalents:
  the free tiers bill $0, but cost caps and the cost report need a number. The gateway's `x-litellm-response-cost`
  header wins when present (Groq, Gemini); Cloudflare calls are priced from the catalog.
- **Provenance**: each model call stores `provider` and `upstream` (migration 0005), read from LiteLLM's
  `x-litellm-model-name` / `x-litellm-model-api-base` headers (else the endpoint host and the response's `model`). A
  Groq model that fell back to its Cloudflare twin is therefore visible per call, and the cost report lists, per entrant,
  which provider and upstream model served how many calls.
- **Gateway client**: 429, 408/409 and 5xx responses and transport errors are retried with exponential backoff and
  jitter (`WW_LLM_MAX_RETRIES`, default 3), honouring `Retry-After`; other 4xx fail at once. A call that still fails
  becomes the player's retry-then-default path, so a provider outage never crashes a game.
- **Agents**: an entrant is `random`, a model id, or `model#variant`, where the variant is a named prompt strategy
  (`baseline`, `strategist`, `evidence`) appended to the system prompt. The leaderboard ranks agents, so a tournament
  of `m`, `m#strategist`, `m#evidence` measures whether a prompt helps a given model. The variant is stored per seat
  (`players.variant`, migration 0004).
- **Cost caps**: `tournaments.cost_cap_usd`. Spend counts every model call of the tournament, failed games included.
  Before each game: if spend + mean cost per finished game would cross the cap, the tournament stops with status
  `capped`. During a game: after every decision the runner's guard compares spend with the cap and aborts the game
  (marked failed, "CostCapExceeded") once it is reached, so the cap is overshot by at most one model call.
- **Fake provider**: `fake/<name>` (enabled with `WW_FAKE_PROVIDER=true`) answers with legal actions read from the
  request schema and charges a cloud-like price, so tournaments, reports and caps run end to end without keys.

### 3.12 Human players
- `HumanPlayer.decide` puts a `request` message (request id, the decision request, the player's view built from its
  visible events, the last rejection) on the seat's outbox and awaits the answer with a timeout
  (`WW_HUMAN_TURN_TIMEOUT_S`, default 180 s). A timeout is an ordinary decision error: one retry, then the safe default.
- The engine validates a human's action exactly like a bot's, so an illegal target comes back as a new `request` with
  the rejection message.
- `HumanHub` keeps the seats in memory: one secret token per seat (returned by `POST /games`, compared in constant
  time). As the runner's event sink it forwards each new event only to the human seats whose visibility includes it,
  so the browser sees the game live and never sees hidden events.
- Request ids make answers idempotent: a reconnect re-sends the open request, and an answer for a stale or duplicated
  request is refused rather than applied to the wrong decision.
- Human games run in the API process (they need its WebSocket), so queue mode rejects them; a restore after a restart
  issues new seat tokens.

## 4. Milestones
1. **Engine and first slice (done)**: full rules, scripted/random players, tests (phase order, information hiding,
   doctor save, win conditions, ties, invalid actions, determinism); LLM player with structured output, retry, notes
   and polls; Postgres repositories, Alembic, API, CLI; one local smoke game; Docker, CI.
2. **Tournaments and leaderboard (done)**: `tournaments` table; seeded, resumable runs (skip finished games); seat/role
   balancing across models (each model plays each role equally often); aggregate metrics with bootstrap CIs; per
   tournament cost report; first published local-model tournament.
3. **Replay viewer (done)**: static site generated from game logs (GitHub Pages): transcript, votes, timeline, reveal toggle,
   per-speech poll swings; leaderboard page. Game resumption by replay; worker processes with `SKIP LOCKED` leases.
4. **Gateway models and prompts (done)**: every model through the shared OpenAI-compatible gateway, provider and
   upstream recorded per call, prompt variants as "agents", cost caps per tournament; an agents tournament and a
   mixed-provider tournament.
5. **Human player (done)**: `HumanPlayer` behind the same interface, decisions over WebSocket, a minimal play UI.
