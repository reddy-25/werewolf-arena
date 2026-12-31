import json

from app.site.build import build_site


def test_site_build_copies_the_viewer_and_indexes_every_tournament(tmp_path):
    bench = tmp_path / "bench"
    (bench / "t1" / "games").mkdir(parents=True)
    report = {"tournament": {"name": "t1", "entrants": ["random"], "created_at": "2026-12-31T00:00:00"},
              "leaderboard": {"games": 1, "wolf_wins": 1, "village_wins": 0}}
    (bench / "t1" / "report.json").write_text(json.dumps(report))
    (bench / "t1" / "games" / "game-000.json").write_text("{}")

    index = build_site(bench, tmp_path / "site")

    assert index["tournaments"][0]["name"] == "t1" and index["tournaments"][0]["replays"] == ["game-000.json"]
    site = tmp_path / "site"
    assert {"index.html", "game.html", "app.js", "style.css", ".nojekyll"} <= {p.name for p in site.iterdir()}
    assert (site / "data" / "t1" / "games" / "game-000.json").exists()
    assert json.loads((site / "data" / "index.json").read_text()) == index
