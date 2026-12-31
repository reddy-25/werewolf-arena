# Tournament `m4-agents-gw`

- Entrants: `local-qwen3-4b`, `local-qwen3-4b#strategist`, `local-qwen3-4b#evidence`
- Games: 12 finished of 12 scheduled (seed 4040); wolves won 7, village 5, no winner 0
- Rules: 2 discussion rounds, 60-word cap, max 10 days, poll_mode=day_start, reveal_on_death=all
- Roles are balanced: each entrant plays every role slot equally often (exact when the game count is a multiple of the entrant count).
- Intervals are 95% bootstrap CIs over games (1000 resamples).

## Leaderboard

| Entrant | Rating | Win rate | As wolf | As village | Wolf survival | Vote accuracy (village) | Suspicion accuracy (village) | Defaults |
|---|---|---|---|---|---|---|---|---|
| `local-qwen3-4b#evidence` | 1627 [1118, 2167] | 50% [35, 67] (n=28) | 62% [29, 100] (n=8) | 45% [17, 75] (n=20) | 38% [0, 75] (n=8) | 73% [53, 88] (n=33) | 65% [48, 81] (n=34) | 0% [0, 2] (n=202) |
| `local-qwen3-4b#strategist` | 1542 [1011, 2083] | 46% [31, 62] (n=28) | 62% [29, 100] (n=8) | 40% [13, 69] (n=20) | 38% [0, 71] (n=8) | 68% [45, 85] (n=28) | 75% [53, 95] (n=28) | 1% [0, 1] (n=196) |
| `local-qwen3-4b` | 1330 [835, 1841] | 43% [26, 57] (n=28) | 50% [14, 86] (n=8) | 40% [14, 68] (n=20) | 50% [14, 86] (n=8) | 86% [71, 100] (n=21) | 57% [37, 75] (n=21) | 0% [0, 0] (n=179) |

Rating: Bradley-Terry over team results (P(wolves win) = sigmoid(h + mean wolf rating - mean village rating)), Elo-like scale centred on 1500. Games with no winner are excluded from the rating.

## Cost report

- Model calls: 580 (3 retries, 5 failed calls, 2 defaulted actions)
- Tokens: 771,108 prompt + 49,635 completion
- Cost: $0.0000 over finished games, $0.0000 including failed or aborted games (cap $0.10, status finished)
- Wall time: 45.2 min (226 s per game)
- Suspicion polls: 83 calls (poll_mode=day_start)
- The same games with a poll after every speech would have needed 957 poll calls and 1454 calls in total: day_start saved 60% of all calls.

| Model | Served by (provider, upstream model: calls) | Calls | Retries | Failed | Prompt tok | Completion tok | Mean latency | Cost |
|---|---|---|---|---|---|---|---|---|
| `local-qwen3-4b` | ollama ollama_chat/qwen3:4b: 580 | 580 | 3 | 5 | 771,108 | 49,635 | 4.6 s | $0.0000 |

Calls by decision kind: inspect 25, kill 47, protect 22, speak 244, suspect 83, vote 125, wolf_chat 34
