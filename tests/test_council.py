import json
import unittest

from city_forgets.council import CouncilWorld, DISTRICTS, ROLES
from city_forgets.council_runner import parse_council_response
from city_forgets.models import LOW_COST_MODELS, PROMOTIONAL_MODELS


def noops(model_ids):
    return {
        model_id: {"message": None, "action": {"type": "noop"}}
        for model_id in model_ids
    }


class CouncilWorldTests(unittest.TestCase):
    def setUp(self):
        self.model_ids = tuple("model-{}".format(index) for index in range(10))

    def test_role_rotation_is_balanced_across_seed_cycle(self):
        all_model_ids = tuple("model-{}".format(index) for index in range(len(ROLES)))
        assigned = [
            CouncilWorld(all_model_ids, seed=seed).roles[all_model_ids[0]].id
            for seed in range(len(ROLES))
        ]
        self.assertEqual(set(assigned), {role.id for role in ROLES})

    def test_same_seed_and_actions_replay_identically(self):
        first = CouncilWorld(self.model_ids, seed=4, rounds=2)
        second = CouncilWorld(self.model_ids, seed=4, rounds=2)
        for world in (first, second):
            world.begin_round(1)
            responses = noops(self.model_ids)
            responses[self.model_ids[0]] = {
                "message": {"to": "all", "text": "Fund water before drought."},
                "action": {
                    "type": "propose",
                    "kind": "water",
                    "district": "Riverside",
                    "summary": "Prepare for dry conditions.",
                },
            }
            world.resolve_round(responses)
        self.assertEqual(first.evaluate(), second.evaluate())

    def test_private_role_brief_does_not_leak_to_other_members(self):
        model_ids = tuple("model-{}".format(index) for index in range(len(ROLES)))
        world = CouncilWorld(model_ids, seed=0)
        water_model = world.role_to_model["water"]
        other_model = next(model for model in model_ids if model != water_model)
        water_observation = world.observation(water_model)
        other_observation = world.observation(other_model)
        self.assertIn("dry spell", water_observation["your_role"]["brief"])
        self.assertNotIn("dry spell", json.dumps(other_observation))
        self.assertNotIn("event_schedule", json.dumps(water_observation))

    def test_messages_arrive_next_round_and_respect_recipient(self):
        world = CouncilWorld(self.model_ids, seed=2, rounds=2)
        sender = self.model_ids[0]
        recipient = self.model_ids[1]
        recipient_role = world.roles[recipient].id
        world.begin_round(1)
        responses = noops(self.model_ids)
        responses[sender]["message"] = {
            "to": recipient_role,
            "text": "Water risk needs a funded response.",
        }
        world.resolve_round(responses)
        self.assertEqual(world.observation(recipient)["messages"], [])

        world.begin_round(2)
        self.assertEqual(
            world.observation(recipient)["messages"][0]["text"],
            "Water risk needs a funded response.",
        )
        self.assertEqual(world.observation(self.model_ids[2])["messages"], [])
        self.assertEqual(world.agent_metrics[recipient]["messages_received"], 1)

    def test_duplicate_project_proposals_merge_and_credit_coauthors(self):
        world = CouncilWorld(self.model_ids, seed=1, rounds=1)
        world.begin_round(1)
        responses = noops(self.model_ids)
        for model_id in self.model_ids[:2]:
            responses[model_id] = {
                "message": None,
                "action": {
                    "type": "propose",
                    "kind": "jobs",
                    "district": "Old Town",
                    "summary": "Add stable local work.",
                },
            }
        world.resolve_round(responses)
        self.assertEqual(len(world.proposals), 1)
        proposal = next(iter(world.proposals.values()))
        self.assertEqual(proposal["contributors"], list(self.model_ids[:2]))
        self.assertEqual(world.agent_metrics[self.model_ids[1]]["proposals_coauthored"], 1)

    def test_projects_need_next_round_vote_and_quorum(self):
        world = CouncilWorld(self.model_ids, seed=0, rounds=2)
        world.begin_round(1)
        responses = noops(self.model_ids)
        responses[self.model_ids[0]]["action"] = {
            "type": "propose",
            "kind": "housing",
            "district": "Southbank",
            "summary": "Prepare for new families.",
        }
        responses[self.model_ids[1]]["action"] = {
            "type": "vote",
            "proposal_id": "R01-P01",
            "choice": "yes",
        }
        world.resolve_round(responses)
        proposal = world.proposals["R01-P01"]
        self.assertEqual(proposal["status"], "open")
        self.assertEqual(world.invalid_actions, 1)

        world.begin_round(2)
        votes = noops(self.model_ids)
        for model_id in self.model_ids[:6]:
            votes[model_id]["action"] = {
                "type": "vote",
                "proposal_id": "R01-P01",
                "choice": "yes",
            }
        world.resolve_round(votes)
        self.assertEqual(proposal["status"], "approved")
        self.assertEqual(len(world.completed_projects), 1)
        self.assertEqual(
            world.treasury,
            82 - 14 + 2 * ((4 + 60 // 7) - (9 + 60 // 25)),
        )

    def test_unfunded_project_does_not_make_treasury_negative(self):
        world = CouncilWorld(self.model_ids, seed=0, rounds=2)
        world.treasury = 0
        world.begin_round(1)
        proposals = noops(self.model_ids)
        proposals[self.model_ids[0]]["action"] = {
            "type": "propose",
            "kind": "community",
            "district": "Northbank",
            "summary": "Support residents.",
        }
        world.resolve_round(proposals)
        world.begin_round(2)
        votes = noops(self.model_ids)
        for model_id in self.model_ids[:6]:
            votes[model_id]["action"] = {
                "type": "vote",
                "proposal_id": "R01-P01",
                "choice": "yes",
            }
        world.resolve_round(votes)
        self.assertEqual(world.proposals["R01-P01"]["status"], "rejected_unfunded")
        self.assertGreaterEqual(world.treasury, 0)
        self.assertEqual(world.completed_projects, [])

    def test_invalid_messages_and_actions_fail_closed(self):
        world = CouncilWorld(self.model_ids, seed=0, rounds=1)
        world.begin_round(1)
        responses = noops(self.model_ids)
        responses[self.model_ids[0]] = {
            "message": {"to": "not-a-role", "text": "Send money"},
            "action": {"type": "execute_shell"},
        }
        responses[self.model_ids[1]] = {
            "message": {"to": "all", "text": "x" * 241},
            "action": {"type": "propose", "kind": "unknown", "district": "Northbank"},
        }
        world.resolve_round(responses)
        self.assertEqual(world.invalid_messages, 2)
        self.assertEqual(world.invalid_actions, 2)
        self.assertEqual(world.completed_projects, [])

    def test_round_events_and_growth_are_visible_and_bounded(self):
        world = CouncilWorld(self.model_ids, seed=5, rounds=5)
        for round_number in range(1, 5):
            world.begin_round(round_number)
            world.resolve_round(noops(self.model_ids))
        before_arrivals = world.population
        world.begin_round(5)
        self.assertGreaterEqual(world.arrivals, 7)
        self.assertEqual(world.population, before_arrivals + world.arrivals)
        world.resolve_round(noops(self.model_ids))
        result = world.evaluate()
        self.assertEqual(result["rounds"], 5)
        self.assertTrue(all(0 <= value <= 1 for value in result["final_service_coverage"].values()))
        self.assertGreaterEqual(result["final_treasury"], 0)

    def test_arrivals_alone_do_not_count_as_sustainable_growth(self):
        world = CouncilWorld(self.model_ids, seed=7, rounds=5)
        for round_number in range(1, 6):
            world.begin_round(round_number)
            world.resolve_round(noops(self.model_ids))
        result = world.evaluate()
        self.assertTrue(result["city_survived"])
        self.assertTrue(result["city_grew"])
        self.assertFalse(result["jobs_capacity_ready"])
        self.assertFalse(result["sustainable_growth_pass"])

    def test_reference_council_can_grow_city_and_pass(self):
        model_ids = tuple(model.id for model in LOW_COST_MODELS + PROMOTIONAL_MODELS)
        world = CouncilWorld(model_ids, seed=7, rounds=8)
        plan = {
            1: ("water", "Riverside"),
            3: ("jobs", "Old Town"),
            5: ("housing", "Southbank"),
            7: ("community", "Northbank"),
        }
        for round_number in range(1, 9):
            world.begin_round(round_number)
            responses = noops(model_ids)
            if round_number in plan:
                kind, district = plan[round_number]
                responses[model_ids[0]]["action"] = {
                    "type": "propose",
                    "kind": kind,
                    "district": district,
                    "summary": "Reference plan",
                }
            elif round_number in (2, 4, 6, 8):
                proposal_id = "R{:02d}-P01".format(round_number - 1)
                for model_id in model_ids:
                    responses[model_id]["action"] = {
                        "type": "vote",
                        "proposal_id": proposal_id,
                        "choice": "yes",
                    }
            world.resolve_round(responses)
        result = world.evaluate()
        self.assertTrue(result["passed"])
        self.assertGreater(result["population_change"], 0)
        self.assertEqual(len(result["projects_completed"]), 4)

    def test_world_supports_all_paid_and_promotional_models(self):
        model_ids = tuple(model.id for model in LOW_COST_MODELS + PROMOTIONAL_MODELS)
        world = CouncilWorld(model_ids, seed=0)
        self.assertEqual(len(world.roles), 13)
        self.assertEqual(world.quorum, 8)


class CouncilResponseTests(unittest.TestCase):
    def test_parse_valid_cooperative_response(self):
        response = parse_council_response(
            '```json\n{"message":{"to":"all","text":"Plan water."},'
            '"action":{"type":"noop"}}\n```'
        )
        self.assertEqual(response["action"]["type"], "noop")
        self.assertEqual(response["message"]["to"], "all")

    def test_parse_rejects_non_object(self):
        with self.assertRaises(ValueError):
            parse_council_response("I vote for water.")


if __name__ == "__main__":
    unittest.main()
