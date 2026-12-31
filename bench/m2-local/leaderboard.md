# Tournament `m2-local`

- Entrants: `ollama/qwen3:4b`, `ollama/gemma3:4b`, `ollama/qwen3-vl:4b`, `random`
- Games: 20 finished of 20 scheduled (seed 2026); wolves won 14, village 6, no winner 0
- Rules: 2 discussion rounds, 60-word cap, max 10 days, poll_mode=day_start, reveal_on_death=all
- Roles are balanced: each entrant plays every role slot equally often (exact when the game count is a multiple of the entrant count).
- Intervals are 95% bootstrap CIs over games (1000 resamples).

## Leaderboard

| Entrant | Rating | Win rate | As wolf | As village | Wolf survival | Vote accuracy (village) | Suspicion accuracy (village) | Defaults |
|---|---|---|---|---|---|---|---|---|
| `ollama/qwen3-vl:4b` | 1873 [1341, 2186] | 46% [32, 59] (n=35) | 80% [54, 100] (n=10) | 32% [11, 54] (n=25) | 60% [29, 89] (n=10) | 67% [48, 83] (n=39) | 56% [32, 78] (n=39) | 0% [0, 0] (n=267) |
| `ollama/qwen3:4b` | 1616 [1007, 2008] | 40% [25, 53] (n=35) | 60% [27, 90] (n=10) | 32% [12, 54] (n=25) | 40% [11, 71] (n=10) | 68% [48, 82] (n=31) | 58% [43, 72] (n=31) | 0% [0, 0] (n=229) |
| `ollama/gemma3:4b` | 1436 [1008, 2072] | 46% [31, 59] (n=35) | 80% [50, 100] (n=10) | 32% [11, 54] (n=25) | 80% [50, 100] (n=10) | 50% [20, 74] (n=22) | 46% [31, 60] (n=37) | 13% [11, 16] (n=260) |
| `random` | 1075 [822, 1508] | 34% [23, 46] (n=35) | 60% [27, 91] (n=10) | 24% [8, 43] (n=25) | 50% [17, 83] (n=10) | 32% [17, 50] (n=31) | 48% [34, 62] (n=31) | 0% [0, 0] (n=224) |

Rating: Bradley-Terry over team results (P(wolves win) = sigmoid(h + mean wolf rating - mean village rating)), Elo-like scale centred on 1500. Games with no winner are excluded from the rating.

## Cost report

- Model calls: 806 (50 retries, 85 failed calls, 35 defaulted actions)
- Tokens: 873,426 prompt + 57,490 completion
- Cost: $0.0000 over finished games, $0.0000 including failed or aborted games
- Wall time: 91.4 min (274 s per game)
- Suspicion polls: 107 calls (poll_mode=day_start)
- The same games with a poll after every speech would have needed 1233 poll calls and 1932 calls in total: day_start saved 58% of all calls.

| Model | Calls | Retries | Failed | Prompt tok | Completion tok | Mean latency | Cost |
|---|---|---|---|---|---|---|---|
| `ollama/gemma3:4b` | 308 | 48 | 83 | 314,160 | 21,287 | 6.1 s | $0.0000 |
| `ollama/qwen3-vl:4b` | 267 | 0 | 0 | 305,432 | 18,193 | 6.8 s | $0.0000 |
| `ollama/qwen3:4b` | 231 | 2 | 2 | 253,834 | 18,010 | 6.7 s | $0.0000 |

Calls by decision kind: inspect 37, kill 71, protect 35, speak 329, suspect 107, vote 177, wolf_chat 50
