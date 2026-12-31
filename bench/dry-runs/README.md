# Dry runs

Tournaments played with the in-process fake provider (`fake/<name>`, `WW_FAKE_PROVIDER=true`): no model, a fixed
legal reply, and a cloud-like price ($1 / $5 per million tokens). They check the machinery (schedules, reports, cost
caps), not play quality, so they are kept out of the published leaderboard (the site only reads `bench/*/report.json`).

- `m4-fake-capped`: agents `fake/a`, `fake/a#strategist`, `fake/a#evidence`, 12 games scheduled, cost cap $0.25. Four
  games finished, the fifth was aborted mid-game when spend reached $0.250062 (one call past the cap), and the
  tournament stopped with status `capped`.
