# Tournament `m4-mixed`

- Entrants: `local-qwen3-4b`, `gpt-oss-20b`, `llama-3.3-70b`, `mistral-small-3.1`
- Games: 3 finished of 8 scheduled (seed 4141); wolves won 3, village 0, no winner 0
- Rules: 2 discussion rounds, 60-word cap, max 10 days, poll_mode=day_start, reveal_on_death=all
- Roles are balanced: each entrant plays every role slot equally often (exact when the game count is a multiple of the entrant count).
- Intervals are 95% bootstrap CIs over games (1000 resamples).

## Leaderboard

| Entrant | Rating | Win rate | As wolf | As village | Wolf survival | Vote accuracy (village) | Suspicion accuracy (village) | Defaults |
|---|---|---|---|---|---|---|---|---|
| `gpt-oss-20b` | 1501 [1497, 1505] | 40% [0, 50] (n=5) | 100% [100, 100] (n=2) | 0% [0, 0] (n=3) | 50% [0, 100] (n=2) | 25% [0, 50] (n=4) | 60% [50, 100] (n=5) | 0% [0, 0] (n=44) |
| `llama-3.3-70b` | 1500 [1494, 1505] | 33% [0, 50] (n=6) | 100% [100, 100] (n=2) | 0% [0, 0] (n=4) | 100% [100, 100] (n=2) | 50% [50, 50] (n=2) | 50% [50, 50] (n=2) | 0% [0, 0] (n=41) |
| `mistral-small-3.1` | 1499 [1494, 1505] | 20% [0, 50] (n=5) | 100% [100, 100] (n=1) | 0% [0, 0] (n=4) | 0% [0, 0] (n=1) | 75% [0, 100] (n=4) | 50% [0, 100] (n=4) | 0% [0, 0] (n=32) |
| `local-qwen3-4b` | 1499 [1494, 1505] | 20% [0, 50] (n=5) | 100% [100, 100] (n=1) | 0% [0, 0] (n=4) | 100% [100, 100] (n=1) | 40% [0, 67] (n=5) | 60% [0, 100] (n=5) | 0% [0, 0] (n=31) |

Rating: Bradley-Terry over team results (P(wolves win) = sigmoid(h + mean wolf rating - mean village rating)), Elo-like scale centred on 1500. Games with no winner are excluded from the rating.

## Cost report

- Model calls: 154 (6 retries, 6 failed calls, 0 defaulted actions)
- Tokens: 175,695 prompt + 9,661 completion
- Cost: $0.0408 over finished games, $0.0446 including failed or aborted games (cap $0.25, status running)
- Wall time: 7.3 min (145 s per game)
- Suspicion polls: 21 calls (poll_mode=day_start)
- The same games with a poll after every speech would have needed 253 poll calls and 386 calls in total: day_start saved 60% of all calls.

| Model | Served by (provider, upstream model: calls) | Calls | Retries | Failed | Prompt tok | Completion tok | Mean latency | Cost |
|---|---|---|---|---|---|---|---|---|
| `gpt-oss-20b` | cloudflare openai/@cf/openai/gpt-oss-20b: 10; groq groq/openai/gpt-oss-20b: 40 | 50 | 6 | 6 | 64,128 | 3,832 | 2.2 s | $0.0102 |
| `llama-3.3-70b` | cloudflare openai/@cf/meta/llama-3.3-70b-instruct-fp8-fast: 41 | 41 | 0 | 0 | 54,203 | 1,620 | 1.8 s | $0.0194 |
| `local-qwen3-4b` | ollama ollama_chat/qwen3:4b: 31 | 31 | 0 | 0 | 28,283 | 2,275 | 6.3 s | $0.0000 |
| `mistral-small-3.1` | cloudflare openai/@cf/mistralai/mistral-small-3.1-24b-instruct: 32 | 32 | 0 | 0 | 29,081 | 1,934 | 1.5 s | $0.0113 |

Calls by decision kind: inspect 4, kill 13, protect 8, speak 62, suspect 24, vote 33, wolf_chat 10
