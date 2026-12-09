"""Export recorded council episodes as static JSON for the replay frontend.

This lets the pixel replay be served as a pure static site (e.g. Vercel)
with no Python server at runtime: ``pixel-game/data/episodes.json`` plus
one ``episode-<source>-<seed>.json`` per recorded episode.

Usage: PYTHONPATH=src python3 scripts/export_replay.py [--out pixel-game/data]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from city_forgets.pixel_server import build_replay, replay_summaries

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "pixel-game" / "data"))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    summaries = replay_summaries()
    (out / "episodes.json").write_text(json.dumps(summaries, indent=1) + "\n")
    total = 0
    for summary in summaries:
        key = summary["key"]
        filename = f"episode-{key.replace(':', '-')}.json"
        data = build_replay(key)
        text = json.dumps(data) + "\n"
        (out / filename).write_text(text)
        total += len(text.encode())
        print(f"{filename}: {len(data['events'])} events, {len(text.encode()) // 1024} KiB")
    print(f"episodes.json: {len(summaries)} episodes; total episode data {total // 1024} KiB -> {out}")


if __name__ == "__main__":
    main()
