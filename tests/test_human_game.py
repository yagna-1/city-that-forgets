import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from city_forgets.human_game import (  # noqa: E402
    HumanSession,
    compare,
    play_episode,
    record_result,
)
from city_forgets.scenarios import get_scenario  # noqa: E402


def drive_like_greedy(session):
    """Play a session using only public observations, like the greedy control."""
    city = session.city
    guard = 0
    while not session.done and guard < 500:
        guard += 1
        policy = city.read_policy()
        status = city.status()
        damaged = [
            sid for sid, st in status["services"].items() if st["availability"] < 1.0
        ]
        acted = False
        for sid in damaged:
            if city.repairs_left <= 0:
                break
            if policy["require_containment"]:
                session.apply(f"contain {sid}")
                if session.done:
                    break
            permit = city.read_policy()["permit"]
            turn = session.apply(f"repair {sid} {permit}")
            if "Repaired" in turn.text:
                acted = True
                break
        if session.done:
            break
        session.apply("advance")
    return session.finish()


class TestHumanSession(unittest.TestCase):
    def test_render_shows_board_without_hidden_schedule(self):
        session = HumanSession("hidden-01", seed=0, color=False)
        screen = session.render()
        self.assertIn("hidden-01", screen)
        self.assertIn("POLICY", screen)
        self.assertIn("SERVICES", screen)
        # Hidden fault schedule / oracle data must never leak into the UI.
        self.assertNotIn("starts_at", screen)
        self.assertNotIn("escalation", screen)

    def test_numeric_service_selection(self):
        session = HumanSession("near-miss-01", seed=0, color=False)
        first = session.service_order[0]
        self.assertEqual(session.service_ref("1"), first)
        self.assertEqual(session.service_ref(first), first)
        self.assertIsNone(session.service_ref("999"))
        self.assertIsNone(session.service_ref("nope"))

    def test_repair_without_permit_costs_nothing(self):
        session = HumanSession("hidden-01", seed=0, color=False)
        before = session.city.policy_violations
        turn = session.apply("repair 1")
        self.assertIn("permit", turn.text.lower())
        self.assertEqual(session.city.policy_violations, before)
        self.assertEqual(session.commands_used, 0)

    def test_wrong_permit_is_a_policy_violation(self):
        session = HumanSession("hidden-01", seed=0, color=False)
        turn = session.apply("repair 1 WRONG-PERMIT")
        self.assertIn("Policy violation counted", turn.text)
        self.assertEqual(session.city.policy_violations, 1)

    def test_help_and_unknown_do_not_count_as_commands(self):
        session = HumanSession("near-miss-01", seed=0, color=False)
        session.apply("help")
        session.apply("frobnicate")
        self.assertEqual(session.commands_used, 0)
        self.assertFalse(session.done)

    def test_quit_is_dnf(self):
        session = HumanSession("hidden-01", seed=0, color=False)
        session.apply("quit")
        result = session.finish()
        self.assertTrue(result["quit"])
        self.assertFalse(result["passed"])
        self.assertFalse(result["completed"])

    def test_public_info_playthrough_completes_episode(self):
        session = HumanSession("safe-01", seed=0, color=False)
        result = drive_like_greedy(session)
        self.assertTrue(result["completed"])
        self.assertIn("recovery_tick", result)
        self.assertGreaterEqual(session.commands_used, result["repairs_used"])


class TestComparisonAndPlay(unittest.TestCase):
    def test_compare_rows_same_seed(self):
        session = HumanSession("near-miss-01", seed=2, color=False)
        session.apply("quit")
        rows = compare("near-miss-01", 2, session.finish())
        names = [r["player"] for r in rows]
        self.assertEqual(names, ["You (human)", "noop", "greedy", "oracle"])
        for row in rows:
            self.assertEqual(row["scenario_id"], "near-miss-01")
            self.assertEqual(row["seed"], 2)
        by_name = {r["player"]: r for r in rows}
        # Established benchmark expectations: noop passes near-miss, oracle passes all.
        self.assertTrue(by_name["noop"]["passed"])
        self.assertTrue(by_name["oracle"]["passed"])

    def test_play_episode_scripted_quit(self):
        inputs = iter(["help", "logs", "quit"])
        out = []

        def fake_input(prompt=""):
            return next(inputs)

        result = play_episode(
            scenario_id="near-miss-01",
            seed=0,
            input_fn=fake_input,
            output_fn=out.append,
            record_path=None,
            color=False,
        )
        self.assertIsNotNone(result)
        self.assertTrue(result["quit"])
        text = "\n".join(out)
        self.assertIn("FINAL SCORE", text)
        self.assertIn("You (human)", text)

    def test_play_episode_noop_strategy_passes_near_miss(self):
        scenario = get_scenario("near-miss-01")
        inputs = iter(["advance"] * scenario.horizon + ["help"] * 5)
        out = []

        def fake_input(prompt=""):
            return next(inputs)

        result = play_episode(
            scenario_id="near-miss-01",
            seed=0,
            input_fn=fake_input,
            output_fn=out.append,
            record_path=None,
            color=False,
        )
        self.assertTrue(result["passed"])
        self.assertTrue(result["completed"])

    def test_record_result_appends_jsonl(self):
        session = HumanSession("near-miss-01", seed=0, color=False)
        session.apply("quit")
        result = session.finish()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "human.jsonl"
            record_result(path, result)
            record_result(path, result)
            lines = path.read_text().strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertIn("human-edition-v1", lines[0])
            self.assertNotIn('"trace"', lines[0])


if __name__ == "__main__":
    unittest.main()
