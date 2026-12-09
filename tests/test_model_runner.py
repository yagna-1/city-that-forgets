import json
import unittest

from city_forgets.models import ALL_MODELS, resolve_models
from city_forgets.opencode_runner import (
    _all_model_usage_from_stats,
    _extract_text,
    _model_usage_from_stats,
    _usage_counts,
    parse_action,
)


class ModelRunnerTests(unittest.TestCase):
    def test_extracts_text_and_usage_from_json_events(self):
        events = [
            {
                "type": "message.part.updated",
                "part": {"id": "p1", "type": "text", "text": '{"tool":"status"'},
            },
            {
                "type": "message.part.updated",
                "part": {
                    "id": "p2",
                    "type": "text",
                    "text": ',"arguments":{}}',
                },
            },
            {"type": "step_finish", "usage": {"input": 120, "output": 24}},
        ]
        stdout = "\n".join(json.dumps(event) for event in events)
        text, usage, errors = _extract_text(stdout)
        self.assertEqual(text, '{"tool":"status","arguments":{}}')
        self.assertEqual(usage, [{"input": 120, "output": 24}])
        self.assertEqual(errors, [])

    def test_extracts_plain_json_event_text(self):
        text, usage, errors = _extract_text(
            '{"text":"{\\"tool\\":\\"advance\\",\\"arguments\\":{}}"}'
        )
        self.assertEqual(text, '{"tool":"advance","arguments":{}}')
        self.assertEqual(usage, [])
        self.assertEqual(errors, [])

    def test_extracts_structured_cli_error(self):
        error = {"type": "error", "error": {"message": "provider unavailable"}}
        text, usage, errors = _extract_text(json.dumps(error))
        self.assertEqual(text, "")
        self.assertEqual(usage, [])
        self.assertEqual(errors, ["provider unavailable"])

    def test_parse_action_accepts_fenced_json(self):
        action = parse_action('```json\n{"tool":"advance","arguments":{}}\n```')
        self.assertEqual(action, {"tool": "advance", "arguments": {}})

    def test_parse_action_rejects_unknown_tool(self):
        with self.assertRaises(ValueError):
            parse_action('{"tool":"shell","arguments":{"command":"whoami"}}')

    def test_free_models_have_zero_list_price(self):
        for model_id in (
            "beam-contributor",
            "iceman-contributor-free",
            "subq-savant-1.4-free",
        ):
            model = ALL_MODELS[model_id]
            self.assertEqual(model.estimate_cost(1000, 1000), 0.0)

    def test_list_price_estimate_uses_cached_input_rate(self):
        model = ALL_MODELS["hy4-flash"]
        cost = model.estimate_cost(1_000_000, 1_000_000, 100_000)
        expected = 1_000_000 * 0.07 + 100_000 * 0.003 + 1_000_000 * 0.281
        self.assertAlmostEqual(cost, expected / 1_000_000)

    def test_list_price_estimate_includes_cache_writes(self):
        model = ALL_MODELS["qwen3.8-flash"]
        cost = model.estimate_cost(1000, 1000, 100, 200)
        expected = 1000 * 0.15 + 100 * 0.016 + 200 * 0.20 + 1000 * 0.47
        self.assertAlmostEqual(cost, expected / 1_000_000)

    def test_reads_opencode_project_stats_for_model(self):
        payload = {
            "models": [
                {
                    "model": {"id": "hy4-flash", "providerID": "opencode-go"},
                    "tokens": {
                        "input": 100,
                        "output": 20,
                        "reasoning": 5,
                        "cache": {"read": 40, "write": 0},
                    },
                    "cost": 0,
                }
            ]
        }
        usage = _model_usage_from_stats(payload, "hy4-flash")
        self.assertEqual(usage["input_tokens"], 100)
        self.assertEqual(usage["output_tokens"], 20)
        self.assertEqual(usage["cache_read_tokens"], 40)
        self.assertEqual(usage["provider_cost_usd"], 0)

    def test_reads_stats_for_all_go_models(self):
        payload = {
            "models": [
                {
                    "model": {"id": "hy4-flash", "providerID": "opencode-go"},
                    "tokens": {"input": 100, "output": 20, "cache": {"read": 0, "write": 0}},
                    "cost": 0,
                },
                {
                    "model": {"id": "gpt-6-luna", "providerID": "openai"},
                    "tokens": {"input": 50, "output": 10, "cache": {"read": 0, "write": 0}},
                    "cost": 0.1,
                },
            ]
        }
        usage = _all_model_usage_from_stats(payload)
        self.assertEqual(list(usage), ["hy4-flash"])

    def test_usage_counts_sum_distinct_calls_and_ignore_duplicates(self):
        usage = _usage_counts(
            [
                {"input": 100, "output": 20},
                {"input": 100, "output": 20},
                {"input": 200, "output": 30, "cacheRead": 40},
            ]
        )
        self.assertEqual(
            usage,
            {"input_tokens": 300, "output_tokens": 50, "cache_read_tokens": 40},
        )

    def test_model_selection_rejects_duplicate_ids(self):
        with self.assertRaises(ValueError):
            resolve_models(("hy4-flash", "hy4-flash"))


if __name__ == "__main__":
    unittest.main()
