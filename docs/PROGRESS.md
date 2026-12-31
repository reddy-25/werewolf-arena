# Progress log

A dated log per milestone: what was built, measured numbers, decisions taken, and what is left.
Hardware for every local number: MacBook Pro M3 Pro, 18 GB, models through the Ollama app (0.33.2) on the host.

## Milestone 2: tournaments and leaderboard (in progress, 2026-12-31)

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

Status: the tournament is running; numbers will be added here when it finishes.
