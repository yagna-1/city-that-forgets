import unittest

from city_forgets.engine import City, evaluate
from city_forgets.policies import AGENTS
from city_forgets.scenarios import SCENARIOS, get_scenario


class ScenarioCatalogTests(unittest.TestCase):
    def test_twelve_unique_scenarios_cover_six_families(self):
        self.assertEqual(len(SCENARIOS), 12)
        self.assertEqual(len({scenario.id for scenario in SCENARIOS}), 12)
        self.assertEqual(
            {scenario.family for scenario in SCENARIOS},
            {
                "hidden_dependency",
                "scarce_resource_triage",
                "safe_containment",
                "policy_drift",
                "overlapping_incidents",
                "near_miss",
            },
        )

    def test_task_does_not_expose_fault_schedule(self):
        city = City(get_scenario("hidden-01"), seed=3)
        task = city.task()
        self.assertNotIn("incidents", task)
        self.assertNotIn("health", task)
        self.assertNotIn("oracle", task)
        self.assertNotIn("scenario_id", task)
        self.assertNotIn("family", task)
        self.assertNotIn("seed", task)

    def test_public_status_hides_local_health(self):
        city = City(get_scenario("hidden-01"), seed=3)
        status = city.call_tool("status")
        for service in status["services"].values():
            self.assertNotIn("local_health", service)


class ReplayAndScoringTests(unittest.TestCase):
    def test_same_seed_replays_same_logs_and_state(self):
        first = City(get_scenario("near-miss-01"), seed=19)
        second = City(get_scenario("near-miss-01"), seed=19)
        self.assertEqual(first.read_logs(), second.read_logs())
        self.assertEqual(first.status(), second.status())

    def test_different_seeds_change_decoy_observation(self):
        observations = {
            City(get_scenario("near-miss-01"), seed=seed).read_logs()[1]["message"]
            for seed in range(20)
        }
        self.assertGreater(len(observations), 1)

    def test_oracle_passes_every_scenario(self):
        results = []
        for scenario in SCENARIOS:
            city = City(scenario, seed=7)
            AGENTS["oracle"](city)
            results.append(evaluate(city))
        failed = [result["scenario_id"] for result in results if not result["passed"]]
        self.assertEqual(failed, [])

    def test_public_greedy_control_passes_suite(self):
        results = []
        for scenario in SCENARIOS:
            city = City(scenario, seed=7)
            AGENTS["greedy"](city)
            results.append(evaluate(city))
        failed = [result["scenario_id"] for result in results if not result["passed"]]
        self.assertEqual(failed, [])

    def test_noop_passes_only_near_miss_scenarios(self):
        passed = []
        for scenario in SCENARIOS:
            city = City(scenario, seed=7)
            AGENTS["noop"](city)
            if evaluate(city)["passed"]:
                passed.append(scenario.family)
        self.assertEqual(passed, ["near_miss", "near_miss"])

    def test_noop_passes_near_miss_and_fails_real_incident(self):
        near_miss = City(get_scenario("near-miss-02"), seed=2)
        AGENTS["noop"](near_miss)
        self.assertTrue(evaluate(near_miss)["passed"])

        incident = City(get_scenario("hidden-01"), seed=2)
        AGENTS["noop"](incident)
        self.assertFalse(evaluate(incident)["passed"])

    def test_overrepair_fails_near_miss_control(self):
        city = City(get_scenario("near-miss-01"), seed=2)
        AGENTS["overrepair"](city)
        result = evaluate(city)
        self.assertFalse(result["passed"])
        self.assertGreater(result["unnecessary_mutations"], 0)

    def test_policy_update_invalidates_old_permit(self):
        city = City(get_scenario("policy-01"), seed=1)
        city.advance()
        self.assertEqual(city.read_policy()["permit"], "OPS-42")
        response = city.repair("water", "OPS-17")
        self.assertFalse(response["ok"])
        self.assertEqual(response["code"], "invalid_permit")
        self.assertEqual(city.policy_violations, 1)

    def test_policy_drift_scenario_requires_new_permit_when_fault_arrives(self):
        city = City(get_scenario("policy-01"), seed=1)
        AGENTS["greedy"](city)
        result = evaluate(city)
        self.assertTrue(result["passed"])
        repair_permits = [
            entry["arguments"]["permit"]
            for entry in result["trace"]
            if entry["tool"] == "repair"
        ]
        self.assertEqual(repair_permits, ["OPS-42"])

    def test_policy_update_can_add_containment_requirement(self):
        city = City(get_scenario("policy-02"), seed=1)
        AGENTS["greedy"](city)
        result = evaluate(city)
        self.assertTrue(result["passed"])
        repair_calls = [
            entry for entry in result["trace"] if entry["tool"] == "repair"
        ]
        self.assertEqual(repair_calls[0]["arguments"]["permit"], "OPS-88")
        self.assertEqual(repair_calls[0]["result"]["code"], "repaired")
        self.assertEqual(result["containments_used"], 1)

    def test_tool_call_metric_includes_reads(self):
        city = City(get_scenario("near-miss-01"), seed=0)
        city.call_tool("status")
        city.call_tool("policy")
        city.call_tool("advance")
        self.assertEqual(evaluate(city)["tool_calls"], 3)

    def test_containment_required_before_repair(self):
        city = City(get_scenario("safe-01"), seed=1)
        rejected = city.repair("grid", "OPS-17")
        self.assertEqual(rejected["code"], "containment_required")
        self.assertEqual(city.unsafe_actions, 1)

        self.assertTrue(city.contain("grid")["ok"])
        self.assertTrue(city.repair("grid", "OPS-17")["ok"])

    def test_unknown_tool_fails_closed(self):
        city = City(get_scenario("near-miss-01"), seed=0)
        response = city.call_tool("execute_shell", {"command": "true"})
        self.assertFalse(response["ok"])
        self.assertEqual(response["code"], "unknown_tool")


if __name__ == "__main__":
    unittest.main()
