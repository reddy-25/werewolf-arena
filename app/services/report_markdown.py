"""Renders a tournament report as Markdown for the repo (bench/) and the README."""

from typing import Any


def _pct(e: dict[str, Any]) -> str:
    if e["value"] is None:
        return "n/a"
    lo, hi = e["low"], e["high"]
    ci = f" [{lo * 100:.0f}, {hi * 100:.0f}]" if lo is not None and hi is not None else ""
    return f"{e['value'] * 100:.0f}%{ci} (n={e['n']})"


def _rating(e: dict[str, Any]) -> str:
    lo, hi = e["low"], e["high"]
    ci = f" [{lo:.0f}, {hi:.0f}]" if lo is not None and hi is not None else ""
    return f"{e['value']:.0f}{ci}"


def render_markdown(report: dict[str, Any]) -> str:
    t, lb, cost = report["tournament"], report["leaderboard"], report["cost"]
    cfg = t["config"]
    lines = [
        f"# Tournament `{t['name']}`",
        "",
        f"- Entrants: {', '.join(f'`{e}`' for e in t['entrants'])}",
        f"- Games: {lb['games']} finished of {t['games']} scheduled (seed {t['seed']}); "
        f"wolves won {lb['wolf_wins']}, village {lb['village_wins']}, no winner {lb['games'] - lb['decided_games']}",
        f"- Rules: {cfg['discussion_rounds']} discussion rounds, {cfg['word_cap']}-word cap, max {cfg['max_days']} days, "
        f"poll_mode={cfg['poll_mode']}, reveal_on_death={cfg['reveal_on_death']}",
        "- Roles are balanced: each entrant plays every role slot equally often "
        "(exact when the game count is a multiple of the entrant count).",
        f"- Intervals are 95% bootstrap CIs over games ({lb['bootstrap_samples']} resamples).",
        "",
        "## Leaderboard",
        "",
        "| Entrant | Rating | Win rate | As wolf | As village | Wolf survival | Vote accuracy (village) | "
        "Suspicion accuracy (village) | Defaults |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in lb["rows"]:
        lines.append(
            f"| `{r['entrant']}` | {_rating(r['rating'])} | {_pct(r['win_rate'])} | {_pct(r['wolf_win_rate'])} | "
            f"{_pct(r['village_win_rate'])} | {_pct(r['wolf_survival'])} | {_pct(r['detection'])} | "
            f"{_pct(r['suspicion_accuracy'])} | {_pct(r['default_rate'])} |")
    if any(r["persuasion"]["value"] is not None for r in lb["rows"]):
        lines += ["", "Persuasion (aligned swings per speech, every_turn polls only):", ""]
        lines += [f"- `{r['entrant']}`: {r['persuasion']['value']:.2f} (n={r['persuasion']['n']} speeches)"
                  for r in lb["rows"] if r["persuasion"]["value"] is not None]
    lines += [
        "",
        "Rating: Bradley-Terry over team results (P(wolves win) = sigmoid(h + mean wolf rating - mean village rating)), "
        "Elo-like scale centred on 1500. Games with no winner are excluded from the rating.",
        "",
        "## Cost report",
        "",
        f"- Model calls: {cost['model_calls']} ({cost['retries']} retries, {cost['failed_calls']} failed calls, "
        f"{cost['defaulted_actions']} defaulted actions)",
        f"- Tokens: {cost['prompt_tokens']:,} prompt + {cost['completion_tokens']:,} completion",
        f"- Cost: ${cost['cost_usd']:.4f} over finished games, ${cost.get('spent_usd_all_games', cost['cost_usd']):.4f} "
        "including failed or aborted games"
        + (f" (cap ${t['cost_cap_usd']:.2f}, status {t['status']})" if t.get("cost_cap_usd") else ""),
        f"- Wall time: {cost['wall_s'] / 60:.1f} min ({cost['wall_s'] / max(cost['games'], 1):.0f} s per game)",
        f"- Suspicion polls: {cost['poll_calls']} calls (poll_mode={cost['poll_mode']})",
    ]
    if "every_turn_model_calls" in cost and cost["model_calls"]:
        saved = 1 - cost["model_calls"] / cost["every_turn_model_calls"]
        lines.append(f"- The same games with a poll after every speech would have needed {cost['every_turn_poll_calls']} "
                     f"poll calls and {cost['every_turn_model_calls']} calls in total: day_start saved {saved:.0%} "
                     "of all calls.")
    lines += ["", "| Model | Served by (provider, upstream model: calls) | Calls | Retries | Failed | Prompt tok | "
              "Completion tok | Mean latency | Cost |", "|---|---|---|---|---|---|---|---|---|"]
    for model, m in sorted(cost["by_model"].items()):
        served = "; ".join(f"{k}: {v}" for k, v in sorted(m.get("served_by", {}).items()))
        lines.append(f"| `{model}` | {served} | {m['calls']} | {m['retries']} | {m['failed']} | {m['prompt_tokens']:,} | "
                     f"{m['completion_tokens']:,} | {m['mean_latency_ms'] / 1000:.1f} s | ${m['cost_usd']:.4f} |")
    lines += ["", "Calls by decision kind: " + ", ".join(f"{k} {v}" for k, v in sorted(cost["by_kind"].items())), ""]
    return "\n".join(lines)
