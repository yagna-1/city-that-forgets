import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class TestCouncilReplay(unittest.TestCase):
    def test_summaries_include_pilot_and_sweep(self):
        from city_forgets.pixel_server import replay_summaries

        summaries = replay_summaries()
        keys = {s["key"] for s in summaries}
        self.assertIn("0:7", keys)  # cooperative pilot seed 7
        self.assertEqual(sum(1 for s in summaries if s["key"].startswith("1:")), 13)

    def test_build_replay_pilot_events(self):
        from city_forgets.pixel_server import build_replay

        data = build_replay("0:7")
        self.assertEqual(data["seed"], 7)
        members = {m["model_id"]: m["role"] for m in data["members"]}
        self.assertEqual(members["beam-contributor"], "health")
        self.assertEqual(len(members), 13)
        traces = [e for e in data["events"] if e["kind"] == "trace"]
        self.assertEqual(len(traces), 104)
        first = traces[0]
        self.assertEqual(first["model_id"], "beam-contributor")
        self.assertEqual(first["action"]["type"], "propose")
        self.assertIn("Old Town clinic coverage is lowest", first["text"])
        projects = [e for e in data["events"] if e["kind"] == "project"]
        self.assertEqual(len(projects), 3)
        self.assertEqual(projects[0]["district"], "Riverside")
        self.assertEqual(projects[0]["project_kind"], "water")
        self.assertEqual(data["history"][-1]["population"], 69)
        self.assertFalse(data["final"]["sustainable_growth_pass"])

    def test_build_replay_sweep_seed_has_failure_event(self):
        from city_forgets.pixel_server import build_replay

        data = build_replay("1:0")
        self.assertEqual(data["seed"], 0)
        kinds = [e["kind"] for e in data["events"]]
        self.assertIn("failure", kinds)


class TestReplayHttp(unittest.TestCase):
    def test_http_replay_roundtrip_and_vendor(self):
        import json
        import threading
        import urllib.request
        import urllib.error

        from city_forgets.pixel_server import make_server

        server = make_server("127.0.0.1", 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(base + "/api/replay/episodes", timeout=10) as r:
                episodes = json.loads(r.read())
            self.assertEqual(len(episodes), 14)

            with urllib.request.urlopen(base + "/api/replay/episode?key=0:7", timeout=10) as r:
                ep = json.loads(r.read())
            self.assertEqual(ep["seed"], 7)
            self.assertTrue(any(e["kind"] == "project" for e in ep["events"]))

            with urllib.request.urlopen(base + "/", timeout=10) as r:
                html = r.read().decode()
            self.assertIn("The City That Forgets", html)
            self.assertIn("pixi.min.js", html)
            self.assertIn("gsap.min.js", html)
            # Replay-only: no live-game UI or endpoints remain.
            self.assertNotIn("Live game", html)
            self.assertNotIn("WASD", html)
            self.assertIn("/_vercel/insights/script.js", html)
            self.assertIn('property="og:image"', html)

            # Static export (what Vercel serves) must match the API summaries.
            with urllib.request.urlopen(base + "/data/episodes.json", timeout=10) as r:
                static_episodes = json.loads(r.read())
            self.assertEqual(len(static_episodes), 14)
            with urllib.request.urlopen(base + "/data/episode-0-7.json", timeout=10) as r:
                static_ep = json.loads(r.read())
            self.assertEqual(static_ep["seed"], 7)

            with urllib.request.urlopen(base + "/vendor/pixi.min.js", timeout=10) as r:
                self.assertGreater(len(r.read()), 100_000)

            # POST is read-only now (the old live-game action endpoint is gone).
            req = urllib.request.Request(
                base + "/api/action",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
