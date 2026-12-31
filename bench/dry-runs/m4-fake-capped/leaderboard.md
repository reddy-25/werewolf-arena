# Tournament `m4-fake-capped`

- Entrants: `fake/a`, `fake/a#strategist`, `fake/a#evidence`
- Games: 4 finished of 12 scheduled (seed 44); wolves won 3, village 1, no winner 0
- Rules: 2 discussion rounds, 60-word cap, max 10 days, poll_mode=day_start, reveal_on_death=all
- Roles are balanced: each entrant plays every role slot equally often (exact when the game count is a multiple of the entrant count).
- Intervals are 95% bootstrap CIs over games (500 resamples).

## Leaderboard

| Entrant | Rating | Win rate | As wolf | As village | Wolf survival | Vote accuracy (village) | Suspicion accuracy (village) | Defaults |
|---|---|---|---|---|---|---|---|---|
| `fake/a#strategist` | 2090 [1503, 2121] | 56% [36, 78] (n=9) | 100% [100, 100] (n=3) | 33% [0, 75] (n=6) | 100% [100, 100] (n=3) | 45% [11, 82] (n=11) | 45% [11, 82] (n=11) | 0% [0, 0] (n=86) |
| `fake/a#evidence` | 1298 [1066, 1673] | 33% [0, 60] (n=9) | 50% [0, 100] (n=2) | 29% [0, 75] (n=7) | 50% [0, 100] (n=2) | 38% [10, 70] (n=13) | 38% [10, 70] (n=13) | 0% [0, 0] (n=81) |
| `fake/a` | 1112 [893, 1502] | 30% [11, 40] (n=10) | 67% [0, 100] (n=3) | 14% [0, 60] (n=7) | 33% [0, 100] (n=3) | 33% [0, 80] (n=12) | 33% [0, 80] (n=12) | 0% [0, 0] (n=79) |

Rating: Bradley-Terry over team results (P(wolves win) = sigmoid(h + mean wolf rating - mean village rating)), Elo-like scale centred on 1500. Games with no winner are excluded from the rating.

## Cost report

- Model calls: 246 (0 retries, 0 failed calls, 0 defaulted actions)
- Tokens: 172,768 prompt + 3,559 completion
- Cost: $0.1906 over finished games, $0.2501 including failed or aborted games (cap $0.25, status capped)
- Wall time: 0.0 min (0 s per game)
- Suspicion polls: 36 calls (poll_mode=day_start)
- The same games with a poll after every speech would have needed 456 poll calls and 666 calls in total: day_start saved 63% of all calls.

| Model | Calls | Retries | Failed | Prompt tok | Completion tok | Mean latency | Cost |
|---|---|---|---|---|---|---|---|
| `fake/a` | 246 | 0 | 0 | 172,768 | 3,559 | 0.0 s | $0.1906 |

Calls by decision kind: inspect 12, kill 20, protect 9, speak 102, suspect 36, vote 51, wolf_chat 16
