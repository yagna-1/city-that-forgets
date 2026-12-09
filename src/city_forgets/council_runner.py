"""Runs a shared city episode with one OpenCode Go session per council member."""

import json
import random
import re
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .council import CouncilWorld
from .models import ModelSpec
from .opencode_runner import (
    _extract_text,
    _read_all_project_usage,
    _usage_delta,
)


def parse_council_response(text: str) -> Dict[str, Any]:
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate)
    decoder = json.JSONDecoder()
    response = None
    for index, character in enumerate(candidate):
        if character != "{":
            continue
        try:
            response, _ = decoder.raw_decode(candidate[index:])
            break
        except ValueError:
            continue
    if not isinstance(response, dict):
        raise ValueError("Model did not return a JSON object")
    message = response.get("message")
    action = response.get("action", {"type": "noop"})
    if message is not None and not isinstance(message, dict):
        raise ValueError("message must be an object or null")
    if not isinstance(action, dict):
        raise ValueError("action must be a JSON object")
    return {"message": message, "action": action}


def _prompt(observation: Dict[str, Any]) -> str:
    return (
        "Council update. Review your role's private brief, public dashboard, "
        "messages, and open proposals. Coordinate before spending city funds. "
        "Each round, send at most one message and take one action. Message "
        "recipients are 'all' or a role ID. Actions: "
        '{"type":"propose","kind":"housing|jobs|power|water|clinic|transit|'
        'food|sanitation|community|park","district":"district name",'
        '"summary":"short public rationale"}; '
        '{"type":"vote","proposal_id":"open proposal ID","choice":"yes|no"}; '
        '{"type":"noop"}. Return exactly one JSON object with keys message and '
        "action. Example: "
        '{"message":{"to":"all","text":"Water and housing need joint funding."},'
        '"action":{"type":"propose","kind":"water","district":"Riverside",'
        '"summary":"Prepare for the forecast drought."}}. '
        "Do not reveal hidden future events as facts unless your role brief "
        "supports them. Current observation:\n"
        + json.dumps(observation, sort_keys=True)
    )


def run_council_episode(
    models: Tuple[ModelSpec, ...],
    seed: int = 0,
    rounds: int = 8,
    timeout_seconds: int = 180,
    concurrency: int = 4,
    executable: Optional[str] = None,
) -> Dict[str, Any]:
    opencode = executable or shutil.which("opencode")
    if not opencode:
        raise RuntimeError("OpenCode CLI not found. Install it or pass executable.")
    if rounds < 1:
        raise ValueError("Rounds must be positive")
    if concurrency < 1:
        raise ValueError("Concurrency must be positive")
    model_ids = tuple(model.id for model in models)
    project_root = Path(__file__).resolve().parents[2]
    world = CouncilWorld(model_ids, seed=seed, rounds=rounds)
    session_ids = {
        model.id: "ses_" + uuid.uuid4().hex
        for model in models
    }
    session_started = set()
    disabled_models = set()
    requests_by_model = {model.id: 0 for model in models}
    latency_by_model = {model.id: 0.0 for model in models}
    failures: List[Dict[str, Any]] = []
    malformed_by_model = {model.id: 0 for model in models}
    stats_before = _read_all_project_usage(opencode, project_root)

    version_result = subprocess.run(
        [opencode, "--version"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    opencode_version = version_result.stdout.strip() or "unknown"

    for round_number in range(1, rounds + 1):
        world.begin_round(round_number)
        # Freeze every observation before any model responds. No turn-order advantage.
        observations = {
            model.id: world.observation(model.id)
            for model in models
        }
        order = list(models)
        random.Random(seed * 1009 + round_number).shuffle(order)
        responses: Dict[str, Optional[Dict[str, Any]]] = {
            model.id: None for model in models
        }

        active_models = [model for model in order if model.id not in disabled_models]

        def invoke(model: ModelSpec):
            session_id = session_ids[model.id]
            command = [
                opencode,
                "run",
                "--model",
                "opencode-go/" + model.id,
                "--agent",
                "city-council",
                "--format",
                "json",
                "--session",
                session_id,
            ]
            if model.id not in session_started:
                command.extend(
                    [
                        "--title",
                        "city-council {}".format(session_id[-8:]),
                        "--archived",
                    ]
                )
            command.append(_prompt(observations[model.id]))
            started = time.monotonic()
            try:
                result = subprocess.run(
                    command,
                    cwd=str(project_root),
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return model, None, time.monotonic() - started, "timeout"
            return model, result, time.monotonic() - started, None

        with ThreadPoolExecutor(
            max_workers=min(concurrency, max(1, len(active_models)))
        ) as executor:
            futures = [executor.submit(invoke, model) for model in active_models]
            for future in as_completed(futures):
                model, completed, elapsed, invocation_error = future.result()
                latency_by_model[model.id] += elapsed
                requests_by_model[model.id] += 1
                if invocation_error == "timeout":
                    disabled_models.add(model.id)
                    failures.append(
                        {
                            "round": round_number,
                            "model_id": model.id,
                            "kind": "timeout",
                            "message": "OpenCode request exceeded timeout",
                        }
                    )
                    continue
                response_text, _, cli_errors = _extract_text(completed.stdout)
                if completed.returncode != 0 or cli_errors:
                    detail = "; ".join(cli_errors)
                    failures.append(
                        {
                            "round": round_number,
                            "model_id": model.id,
                            "kind": "opencode_error",
                            "message": detail
                            or completed.stderr.strip()
                            or response_text
                            or "OpenCode returned no response",
                        }
                    )
                    disabled_models.add(model.id)
                    continue
                session_started.add(model.id)
                try:
                    responses[model.id] = parse_council_response(response_text)
                except ValueError as error:
                    malformed_by_model[model.id] += 1
                    failures.append(
                        {
                            "round": round_number,
                            "model_id": model.id,
                            "kind": "malformed_output",
                            "message": str(error),
                        }
                    )

        world.resolve_round(responses)

    result = world.evaluate()
    stats_after = _read_all_project_usage(opencode, project_root)
    usage_by_model: Dict[str, Any] = {}
    if stats_before is not None and stats_after is not None:
        empty_usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "provider_cost_usd": 0.0,
        }
        for model in models:
            delta = _usage_delta(
                stats_before.get(model.id, empty_usage),
                stats_after.get(model.id, empty_usage),
            )
            delta["list_price_estimate_usd"] = model.estimate_cost(
                delta["input_tokens"],
                delta["output_tokens"],
                delta["cache_read_tokens"],
                delta["cache_write_tokens"],
            )
            usage_by_model[model.id] = delta
        usage_source = "OpenCode project stats delta"
    else:
        usage_source = "unavailable"

    result.update(
        {
            "benchmark": "city-council",
            "benchmark_version": "0.2.1",
            "opencode_version": opencode_version,
            "catalog_snapshot_date": "2026-12-08",
            "max_model_requests": len(models) * rounds,
            "model_requests": sum(requests_by_model.values()),
            "concurrency": concurrency,
            "model_requests_by_model": requests_by_model,
            "latency_seconds_by_model": {
                model_id: round(seconds, 3)
                for model_id, seconds in latency_by_model.items()
            },
            "malformed_outputs_by_model": malformed_by_model,
            "disabled_models": sorted(disabled_models),
            "failures": failures,
            "usage_by_model": usage_by_model,
            "usage_source": usage_source,
            "model_terms": {
                model.id: {
                    "input_per_million": model.input_per_million,
                    "output_per_million": model.output_per_million,
                    "go_monthly_allowance": model.go_monthly_allowance,
                    "go_plus_monthly_allowance": model.go_plus_monthly_allowance,
                    "teams_monthly_allowance": model.teams_monthly_allowance,
                    "promotional": model.promotional,
                    "training": model.training,
                    "note": model.note,
                }
                for model in models
            },
        }
    )
    return result
