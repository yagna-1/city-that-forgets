"""Replay server: serves the pixel council-replay page and recorded episodes.

Replay-only by design. There is no live game state, no player actions, and
no simulator session on this server: episodes are read from the recorded
runner outputs in ``runs/*.jsonl`` (cooperative pilot + role-rotation sweep)
and turned into a browsable event timeline for the frontend.
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

REPLAY_SOURCES = [
    ("Cooperative pilot", "council.jsonl"),
    ("Role-rotation sweep", "council-role-sweep-20261208.jsonl"),
]

_INDEX = Path(__file__).resolve().parents[2] / "pixel-game" / "index.html"
_VENDOR = Path(__file__).resolve().parents[2] / "pixel-game" / "vendor"
_VENDOR_FILES = {"pixi.min.js", "gsap.min.js"}


def _load_replay_episodes() -> List[Dict[str, Any]]:
    root = Path(__file__).resolve().parents[2] / "runs"
    out: List[Dict[str, Any]] = []
    for source_idx, (label, filename) in enumerate(REPLAY_SOURCES):
        path = root / filename
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            ep = json.loads(line)
            if "trace" not in ep:
                continue
            out.append({"_source_idx": source_idx, "_source_label": label, "_ep": ep})
    return out


def replay_summaries() -> List[Dict[str, Any]]:
    summaries = []
    for item in _load_replay_episodes():
        ep = item["_ep"]
        summaries.append(
            {
                "key": f"{item['_source_idx']}:{ep.get('seed')}",
                "label": f"{item['_source_label']} · seed {ep.get('seed')}",
                "seed": ep.get("seed"),
                "rounds": ep.get("rounds"),
                "members": ep.get("members"),
                "passed": ep.get("passed"),
                "sustainable_growth_pass": ep.get("sustainable_growth_pass"),
                "population_change": ep.get("population_change"),
                "projects_completed": len(ep.get("projects_completed") or []),
                "events_hint": len(ep.get("trace") or []),
            }
        )
    return summaries


def build_replay(key: str) -> Dict[str, Any]:
    source_idx, seed_text = key.split(":", 1)
    seed = int(seed_text)
    match = None
    for item in _load_replay_episodes():
        if item["_source_idx"] == int(source_idx) and item["_ep"].get("seed") == seed:
            match = item
            break
    if match is None:
        raise KeyError(key)
    ep = match["_ep"]

    events: List[Dict[str, Any]] = []
    logs_by_round: Dict[int, List[Dict[str, Any]]] = {}
    for entry in ep.get("logs") or []:
        logs_by_round.setdefault(int(entry.get("round", 0)), []).append(entry)
    traces_by_round: Dict[int, List[Dict[str, Any]]] = {}
    for t in ep.get("trace") or []:
        traces_by_round.setdefault(int(t.get("round", 0)), []).append(t)
    projects_by_round: Dict[int, List[Dict[str, Any]]] = {}
    for p in ep.get("projects_completed") or []:
        projects_by_round.setdefault(int(p.get("round", 0)), []).append(p)
    failures_by_round: Dict[int, List[Dict[str, Any]]] = {}
    for f in ep.get("failures") or []:
        failures_by_round.setdefault(int(f.get("round", 0)), []).append(f)

    for entry in logs_by_round.get(0, []):
        events.append({"kind": "log", "round": 0, "text": entry.get("message", "")})
    for rnd in range(1, int(ep.get("rounds") or 0) + 1):
        for entry in logs_by_round.get(rnd, []):
            events.append({"kind": "log", "round": rnd, "text": entry.get("message", "")})
        for t in traces_by_round.get(rnd, []):
            message = t.get("message") or {}
            events.append(
                {
                    "kind": "trace",
                    "round": rnd,
                    "model_id": t.get("model_id"),
                    "role": t.get("role"),
                    "text": message.get("text") or "",
                    "to": message.get("to") or "",
                    "action": t.get("action") or {},
                    "outcome": t.get("outcome") or "",
                }
            )
        for f in failures_by_round.get(rnd, []):
            events.append(
                {
                    "kind": "failure",
                    "round": rnd,
                    "model_id": f.get("model_id"),
                    "text": f.get("message") or "",
                    "failure_kind": f.get("kind") or "",
                }
            )
        for p in projects_by_round.get(rnd, []):
            events.append(
                {
                    "kind": "project",
                    "round": rnd,
                    "proposal_id": p.get("proposal_id"),
                    "district": p.get("district"),
                    "project_kind": p.get("kind"),
                    "cost": p.get("cost"),
                    "yes_votes": p.get("yes_votes"),
                    "no_votes": p.get("no_votes"),
                    "contributors": p.get("contributors") or [],
                }
            )

    history = []
    for h in ep.get("history") or []:
        history.append(
            {
                "round": h.get("round"),
                "population": h.get("population"),
                "population_change": h.get("population_change"),
                "treasury": h.get("treasury"),
                "wellbeing": h.get("wellbeing"),
                "trust": h.get("trust"),
                "average_service_coverage": h.get("average_service_coverage"),
                "districts": {
                    name: {
                        "population": d.get("population"),
                        "housing_capacity": d.get("housing_capacity"),
                        "job_capacity": d.get("job_capacity"),
                        "service_coverage": d.get("service_coverage"),
                    }
                    for name, d in (h.get("districts") or {}).items()
                },
            }
        )

    return {
        "key": key,
        "label": f"{match['_source_label']} · seed {seed}",
        "seed": seed,
        "rounds": ep.get("rounds"),
        "members": [
            {"model_id": mid, "role": role}
            for mid, role in (ep.get("role_assignment") or {}).items()
        ],
        "history": history,
        "events": events,
        "final": {
            "passed": ep.get("passed"),
            "sustainable_growth_pass": ep.get("sustainable_growth_pass"),
            "city_survived": ep.get("city_survived"),
            "city_grew": ep.get("city_grew"),
            "initial_population": ep.get("initial_population"),
            "final_population": ep.get("final_population"),
            "population_change": ep.get("population_change"),
            "final_wellbeing": ep.get("final_wellbeing"),
            "final_trust": ep.get("final_trust"),
            "final_treasury": ep.get("final_treasury"),
            "housing_capacity_ready": ep.get("housing_capacity_ready"),
            "jobs_capacity_ready": ep.get("jobs_capacity_ready"),
            "critical_crisis_rounds": ep.get("critical_crisis_rounds"),
            "projects_completed": len(ep.get("projects_completed") or []),
            "messages": sum(1 for t in ep.get("trace") or [] if t.get("message")),
            "invalid_messages": ep.get("invalid_messages"),
            "missed_turns": ep.get("missed_turns"),
        },
    }


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:  # quiet
        pass

    def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        self._send(json.dumps(payload).encode("utf-8"), "application/json", status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        if route in ("/", "/index.html"):
            self._send(_INDEX.read_bytes(), "text/html; charset=utf-8")
            return
        if route.startswith("/vendor/"):
            name = Path(route).name
            if name in _VENDOR_FILES:
                self._send((_VENDOR / name).read_bytes(), "text/javascript; charset=utf-8")
            else:
                self._send_json({"error": "not found"}, 404)
            return
        if route.startswith("/data/"):
            name = Path(route).name
            data_file = _INDEX.parent / "data" / name
            if name.endswith(".json") and data_file.is_file():
                self._send(data_file.read_bytes(), "application/json")
            else:
                self._send_json({"error": "not found"}, 404)
            return
        if route == "/api/replay/episodes":
            self._send_json(replay_summaries())
            return
        if route == "/api/replay/episode":
            key = parse_qs(parsed.query).get("key", [""])[0]
            try:
                self._send_json(build_replay(key))
            except (KeyError, ValueError):
                self._send_json({"error": "unknown replay episode"}, 404)
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        # Replay-only server: no game actions exist to post to.
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._send_json({"error": "replay is read-only"}, 405)


def make_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), _Handler)


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="city-forgets-replay", description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port)
    print(f"Council replay running at http://{args.host}:{server.server_address[1]}/  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
