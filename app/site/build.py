"""Builds the static replay site from tournament exports (the output of `werewolf report`).

    bench/<tournament>/report.json        leaderboard + cost report
    bench/<tournament>/games/game-NNN.json replay logs (events + roster, no prompts)

The site is plain HTML/CSS/JS that fetches those JSON files, so it needs no database and no build tooling and can be
served by GitHub Pages straight from the build output.
"""

import json
import shutil
from pathlib import Path
from typing import Any

STATIC = Path(__file__).parent / "static"


def build_site(bench: Path, out: Path) -> dict[str, Any]:
    """Copy the viewer and every tournament found under `bench` into `out`. Returns the site index."""
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(STATIC, out)
    tournaments: list[dict[str, Any]] = []
    for report_path in sorted(bench.glob("*/report.json")):
        report = json.loads(report_path.read_text())
        name = report["tournament"]["name"]
        target = out / "data" / name
        (target / "games").mkdir(parents=True)
        shutil.copy(report_path, target / "report.json")
        games = sorted((report_path.parent / "games").glob("game-*.json"))
        for game in games:
            shutil.copy(game, target / "games" / game.name)
        lb = report["leaderboard"]
        tournaments.append({
            "name": name,
            "entrants": report["tournament"]["entrants"],
            "games": lb["games"],
            "wolf_wins": lb["wolf_wins"],
            "village_wins": lb["village_wins"],
            "created_at": report["tournament"]["created_at"],
            "replays": [g.name for g in games],
        })
    tournaments.sort(key=lambda t: t["created_at"], reverse=True)
    index = {"tournaments": tournaments}
    (out / "data" / "index.json").parent.mkdir(parents=True, exist_ok=True)
    (out / "data" / "index.json").write_text(json.dumps(index, indent=1))
    (out / ".nojekyll").write_text("")
    return index
