# Progress log

A dated log per milestone: what was built, measured numbers, decisions taken, and what is left.
Hardware for every local number: MacBook Pro M3 Pro, 18 GB, models through the Ollama app (0.33.2) on the host.

## Milestone 2: tournaments and leaderboard (done, 2026-12-31)

Built
- Rule options, both configurable per game and per tournament:
  - `reveal_on_death: all | votes_only`, default **all** (classic rules: a night kill also reveals the victim's role).
  - `poll_mode: every_turn | day_start | off`, default **day_start** (one private suspicion poll per day instead of one
    after every speech). Per-speech persuasion swings need `every_turn`; `day_start` still measures suspicion accuracy.
- `tournaments` table, `games.tournament_id` / `tournament_index` (migration 0002).
- Balanced schedule (`app/domain/schedule.py`): in game g, role slot r is played by entrant (r + g) mod M, then the slots
  are shuffled over the seats. Over any M consecutive games every entrant plays every role equally often, and the two
  wolves are always different entrants.
- Seeded, resumable runs: game seed = tournament seed x 1000 + index; finished games are skipped on resume, so long
  tournaments run in chunks (`werewolf tournament --name ... --max-games 4`).
- Leaderboard (`app/domain/leaderboard.py`): per entrant win rate (overall / as wolf / as village), wolf survival,
  village vote accuracy, village suspicion accuracy, persuasion (every_turn only), default rate, and a Bradley-Terry team
  rating on an Elo-like scale. Every number has a 95% bootstrap CI (1000 resamples of whole games).
- Cost report: calls, retries, failed calls, defaults, tokens, $ and wall time, by model and by decision kind, plus the
  counterfactual call count with `every_turn` polls for the same games.
- API: `POST /tournaments`, `GET /tournaments[/{id}]`, `POST /tournaments/{id}/resume`, `GET /tournaments/{id}/report`.
  CLI: `werewolf tournament`, `werewolf report`.
- Ollama client: some models (qwen3-vl with `think=false`) return the reply in `thinking` with an empty `content`; the
  client now falls back to `thinking`.

Decisions taken on the user's behalf
- Entrants for the first tournament: `ollama/qwen3:4b`, `ollama/gemma3:4b`, `ollama/qwen3-vl:4b` (the only other chat
  model installed; `qwen3-33k` is a qwen3:4b variant) and a `random` baseline, so the leaderboard has a floor.
- 20 games (a multiple of 4 entrants, so roles are exactly balanced), seed 2026, default rules.
- Runs in chunks of a few games under the shared heavy-job lock.

Results: tournament `m2-local` (`bench/m2-local/`, replays on the site)
- 20 of 20 games finished, 0 failed attempts. Wolves won 14, village 6, every game ended by day 2-4.
- Ran 06:07-16:02 in chunks of 4 games under the shared heavy lock (other projects ran in between). Model time was
  91.4 min in total, 274 s per game. Games 1-8 ran on the milestone 2 code and games 9-20 on the current code (the DB
  was migrated to 0004 first). Rules, prompts and model calls are identical between the two.
- Leaderboard (Bradley-Terry rating, 95% bootstrap CI over games, 1000 resamples):
  - qwen3-vl:4b: 1873 [1341, 2186]
  - qwen3:4b: 1616 [1007, 2008]
  - gemma3:4b: 1436 [1008, 2072]
  - random: 1075 [822, 1508]
  The intervals overlap; 20 games cannot rank the three models.
- Village vote accuracy: qwen3-vl 67% [48, 83], qwen3 68% [48, 82], gemma3 50% [20, 74], random 32% [17, 50].
- Robustness: gemma3:4b had 83 failed calls, 48 retries and 13% defaulted decisions. It closes JSON strings with a
  curly quote (”), and Ollama's schema grammar does not stop it. qwen3:4b had 2 failed calls (read timeouts during model
  swaps); qwen3-vl had none.
- Cost: 806 calls, 873,426 prompt + 57,490 completion tokens, $0.
- Poll savings: day_start made 107 poll calls. The same games with every_turn polls would have needed 1,233 poll calls
  and 1,932 calls in total, so day_start saved 58% of all calls (64% of the smoke game's calls were polls).
- Throughput finding: Ollama kept only one model loaded, so every model change reloaded weights (calls averaged 6-7 s,
  some took up to 95 s, against 2 s in the single-pair smoke game).

Left: more games, to separate the models (the CIs are wide at n=20); a lenient JSON repair for the curly-quote failure
(not applied mid-tournament, so robustness numbers stay comparable).

## Milestone 3: replay viewer, resumption, queue workers (done, 2026-12-31)

Built
- Static replay site (`app/site`): plain HTML/CSS/JS, no build step. `werewolf report` exports each tournament to
  `bench/<name>/` (report.json, leaderboard.md, one replay log per game without prompts); `werewolf site` copies the
  viewer and the exports into `_site/`.
  - Leaderboard page: the table with 95% CIs (and CI bars), the cost line, the list of games.
  - Replay page: seats with models, a timeline, transcript and votes; a reveal toggle shows roles, wolf chat, night
    actions, private polls, notes and defaults; with `every_turn` polls each speech shows how many private suspicions it
    moved and how many moved the speaker's way.
- GitHub Pages: `.github/workflows/pages.yml` rebuilds the site on every push that touches `bench/` or the viewer and
  publishes it on the `gh-pages` branch. Live at https://reddy-25.github.io/werewolf-arena/.
- Game resumption by replay: the engine keeps an action log (`game_actions`, migration 0003, written before each step's
  events). A fresh engine with the same seed and seat roles replays it, the replayed events are checked against the
  stored ones, and the game continues. At API startup, games the process was running are resumed this way.
- Queue mode (`WW_RUN_MODE=queue`): the API only enqueues; `werewolf worker --slots N` claims games with
  `FOR UPDATE SKIP LOCKED`, holds a lease (`games.lease_owner`, `lease_until`) that it extends every lease/3, and takes
  over games whose lease expired (resuming them by replay). A worker that lost its lease stops without touching the
  game.
- Tests: replay rebuilds an identical game (including seeded defaults); an interrupted game resumes and finishes with
  its stored events as a prefix; on Postgres, 4 concurrent claims on 3 queued games get 3 distinct games, a wrong owner
  cannot heartbeat, an expired lease is taken over, and a worker drains the queue.

Decisions taken on the user's behalf
- Pages is served from a `gh-pages` branch that the workflow force-pushes (the token cannot enable Pages through the
  API; pushing a `gh-pages` branch enabled it). The user's `reddy-25.github.io` repo was not touched.
- Resumed games are exact on the engine side; a random bot's RNG and an LLM's per-call seed restart, so a resumed game
  is valid but not bit-identical to an uninterrupted run. Fixed seat roles are stored in the game config so a restore
  rebuilds the same RNG state.
- Human seats (milestone 5) need the API process, so queue mode rejects games with humans.

Update: `bench/m2-local` is committed and the live site shows its leaderboard and 20 replays.

## Milestone 4: gateway, prompt variants as agents, cost caps (done, 2026-12-31)

Built
- Gateway path: the app reads the gateway's own LiteLLM config (`infra/litellm.yaml`) for the accepted model names,
  prices (`model_info.*_cost_per_token`) and per-model parallelism (`model_info.max_parallel_requests`). The
  OpenAI-compatible client retries 429/408/409/5xx and transport errors with exponential backoff and jitter, honouring
  `Retry-After`; other 4xx fail at once. Cost: the gateway's `x-litellm-response-cost` header, else the catalog price.
- Fake provider `fake/<name>` (`WW_FAKE_PROVIDER=true`): legal actions from the request schema, token counts from the
  prompt size, priced like a small cloud model ($1 / $5 per million tokens).
- Prompt variants as agents: entrants `model#variant` with variants `baseline`, `strategist`, `evidence`;
  `players.variant` column (migration 0004); the leaderboard, replays and API show the agent label.
- Per-tournament cost caps (`--cost-cap`, `cost_cap_usd`): pre-game projection (spend + mean cost per game) and an
  in-game guard after every decision; status `capped`; overshoot bounded by one model call.
- Tests: gateway retry with Retry-After, request shape, catalog pricing, header cost, no retry on 400; router accepts
  only catalog models; a capped tournament stops within one call of the cap and does not restart; variant prompts
  reach only the seats that use them.

Decisions taken on the user's behalf
- Cloud models (claude-haiku, gpt-4o-mini): **not run (no key)**. They are configured in `infra/litellm.yaml` with
  their list prices, and the same code path is exercised with the fake provider and a local model behind the gateway.
- Variants are short system-prompt additions, not different pipelines, so a comparison isolates the prompt.

Dry run (fake provider, `bench/dry-runs/m4-fake-capped`): agents `fake/a`, `fake/a#strategist`, `fake/a#evidence`,
12 games scheduled, cap $0.25. Four games finished ($0.19); the fifth was aborted mid-game at $0.250062 spent (one
call past the cap) and the tournament stopped as `capped`. The report now shows spend over finished games and over
all games.

Gateway check (16:20): our LiteLLM container (port 8240) starts with `infra/litellm.yaml` and lists claude-haiku,
gpt-4o-mini and qwen3-4b. Current LiteLLM images refuse to start without a master key, so compose now passes
`LITELLM_MASTER_KEY` from `.env` (the app sends the same value as `WW_LITELLM_API_KEY`). Cloud runs: not run (no key).

Superseded (evening): the runs left open here (the agents tournament and one gateway game) were done through the shared gateway instead, below. A first
`m4-agents` (entrants `ollama/qwen3:4b`, `#strategist`, `#evidence`, seed 4040) had in fact played 6 of 12 games on the
old direct Ollama path at 16:12-16:34 IST before it stopped; it stays in the database unfinished and is not published.

### Switch to the shared gateway (2026-12-31, evening)

Built
- One model path: every player call goes to `WW_LLM_BASE_URL` (default `http://localhost:8090/v1`, the shared LiteLLM
  gateway; `http://host.docker.internal:8090/v1` from the app container) with `WW_LLM_API_KEY`. The client is generic
  OpenAI-compatible (base URL includes `/v1`). The direct Ollama client and the `ollama/` prefix are gone; entrants are
  gateway names (`local-qwen3-4b`, `gpt-oss-20b`, `llama-3.3-70b`, ...). The fake provider stays for tests.
- `infra/models.yaml` (`WW_LLM_MODELS_FILE`) replaces `infra/litellm.yaml`: accepted names, list-price equivalents for
  cost caps (used when the gateway sends no `x-litellm-response-cost`, i.e. for Cloudflare), `max_parallel`, and extra
  request `params` (`reasoning_effort: low` for gpt-oss; `num_ctx: 8192` and `reasoning_effort: none` for local qwen3,
  since Ollama's default window is 4096).
- Provenance: `model_calls.upstream` (migration 0005) and `provider` come from LiteLLM's `x-litellm-model-name` /
  `x-litellm-model-api-base` headers; the cost report lists per entrant which provider and upstream model served how
  many calls.
- The project's own `litellm` compose profile (port 8240) is retired; DESIGN.md §3.11 explains why.
- Tests: gateway client (retry with Retry-After, URL and auth, catalog params and prices, provider from headers, no
  retry on 400), router accepts only catalog names, `served_by` reaches the tournament report.

Agents tournament `m4-agents-gw` (bench/m4-agents-gw): `local-qwen3-4b` baseline / `#strategist` / `#evidence`, 12/12
games, seed 4040, cap $0.10, all 580 calls served by `ollama ollama_chat/qwen3:4b` through the gateway. Wolves 7-5.
Ratings: evidence 1627 [1118, 2167], strategist 1542 [1011, 2083], baseline 1330 [835, 1841]: the intervals overlap, so
12 games do not separate the prompts. Village vote accuracy: baseline 86% [71, 100], strategist 68%, evidence 73%;
suspicion accuracy: strategist 75%, evidence 65%, baseline 57%. 5 failed calls, 2 defaulted actions, $0, 45 min
(226 s per game).

Mixed-provider tournament `m4-mixed` (bench/m4-mixed): `local-qwen3-4b` (ollama), `gpt-oss-20b` (groq),
`llama-3.3-70b` and `mistral-small-3.1` (cloudflare), 8 games scheduled, seed 4141, cap $0.25, chunks of 2.
- **3 of 8 games finished**, then Cloudflare's daily free allowance (10,000 neurons, shared by every project on the
  account) ran out during game 4: llama and mistral calls returned 429 "used up your daily free allocation". The run was
  stopped by hand and game 4 marked failed (it is replayed from its seed on resume). Resume after the daily reset (00:00
  UTC) with `werewolf tournament --name m4-mixed --max-games 2`.
- Wolves won all 3 games, so the ratings are flat (~1500); nothing about the models can be read from 3 games.
- Provenance shows the gateway's fallback at work: `gpt-oss-20b` was served 40 times by `groq/openai/gpt-oss-20b` and
  10 times by `openai/@cf/openai/gpt-oss-20b` (Groq's 8k tokens/min cap triggers the fallback quickly, since prompts
  are ~1.3k tokens). 6 of those 10 Cloudflare replies were empty or raw `<|start|>assistant` text with no JSON, which
  the retry absorbed (0 defaulted actions).
- 154 calls, 176k prompt + 9.7k completion tokens, $0.04 at list-price equivalents ($0 billed), 145 s per game.

Decisions taken on the user's behalf
- Retired our own LiteLLM profile rather than keep it as an alternative: any OpenAI-compatible URL (including Ollama's
  `/v1`) is the self-contained alternative, without a second gateway config to maintain.
- The agents run was published under a new name (`m4-agents-gw`) so the 6 direct-Ollama games are not mixed with
  gateway games in one leaderboard.
- Gemini was not used: a test call with `reasoning_effort: low` hung for 2 minutes and `minimal` was refused.

## Milestone 5: human player (done, 2026-12-31)

Built
- `HumanPlayer` behind the same `Player` protocol; `HumanHub` holds the seats (secret token each) and, as the runner's
  event sink, streams each new event to the human seats allowed to see it.
- `WS /games/{id}/play?seat=&token=`: server messages `request` (id, request, view, last rejection), `events`,
  `game_over`, `error`; client message `{"type": "action", "request_id", "action"}`. Wrong token: close code 4403.
- `POST /games` accepts `{"kind": "human"}` seats and returns a token and WebSocket path per human seat.
- `/play`: a single-page UI (no build step): pick the bots, play your seat (target buttons, a speech box, private notes),
  see the transcript live and the roles at the end.
- Tests: a human plays a full game over the WebSocket (an illegal target is rejected and retried, no defaults, no
  hidden events reach the browser, a wrong token is refused); a silent human times out into the default path.
- Checked end to end against a real uvicorn server (port 8202, separate database): a human seat with 3 fake-model bots
  and 3 random bots played to game_over over a real WebSocket (16 requests, 51 event messages).

Decisions taken on the user's behalf
- Request ids on every request: without them a reconnect (which re-sends the open request) let one answer be applied
  to the next decision. Found by the WebSocket test.
- Turn timeout 180 s, then the usual retry and safe default, so an idle browser cannot stall a game forever.
- Human games stay in the API process; queue mode rejects them.
