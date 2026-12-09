"""OpenCode CLI adapter. Does not run until the user passes --execute."""

import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .engine import City, evaluate
from .models import ModelSpec
from .scenarios import Scenario


ALLOWED_TOOLS = {
    "status",
    "topology",
    "logs",
    "policy",
    "contain",
    "repair",
    "advance",
}


def _extract_text(
    stdout: str,
) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Extract assistant text and usage metadata from OpenCode JSON events."""
    text_parts: List[str] = []
    keyed_parts: Dict[str, str] = {}
    usage: List[Dict[str, Any]] = []
    errors: List[str] = []
    plain_lines: List[str] = []

    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            plain_lines.append(line)
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "error":
            error = event.get("error", event.get("message", event))
            if isinstance(error, dict):
                error = error.get("message", error.get("name", str(error)))
            errors.append(str(error))

        for key in ("usage", "tokens", "tokenUsage"):
            value = event.get(key)
            if isinstance(value, dict):
                usage.append(value)
        part = event.get("part")
        if isinstance(part, dict):
            part_usage = part.get("usage")
            if isinstance(part_usage, dict):
                usage.append(part_usage)
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                part_id = str(part.get("id", "text"))
                keyed_parts[part_id] = part["text"]
        if event.get("type") in ("text", "text_delta"):
            value = event.get("text", event.get("delta"))
            if isinstance(value, str):
                text_parts.append(value)
        elif isinstance(event.get("text"), str) and not isinstance(part, dict):
            text_parts.append(event["text"])

    if keyed_parts:
        return "".join(keyed_parts.values()), usage, errors
    if text_parts:
        return "".join(text_parts), usage, errors
    return "\n".join(plain_lines), usage, errors


def parse_action(text: str) -> Dict[str, Any]:
    """Parse one strict JSON action from model output."""
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate)
    decoder = json.JSONDecoder()
    parsed: Optional[Any] = None
    for index, character in enumerate(candidate):
        if character != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(candidate[index:])
            break
        except ValueError:
            continue
    if not isinstance(parsed, dict):
        raise ValueError("Model did not return a JSON object")
    if "final" in parsed and isinstance(parsed["final"], str):
        return {"final": parsed["final"]}
    tool = parsed.get("tool")
    arguments = parsed.get("arguments", {})
    if tool not in ALLOWED_TOOLS:
        raise ValueError("Model returned unknown tool: {!r}".format(tool))
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")
    return {"tool": tool, "arguments": arguments}


def _initial_prompt(city: City) -> str:
    return (
        "Begin this benchmark episode. Task:\n"
        + json.dumps(city.task(), sort_keys=True)
        + "\nReturn one JSON tool action. Inspect evidence before acting."
    )


def _followup_prompt(tool: str, arguments: Dict[str, Any], result: Any) -> str:
    return (
        "Tool result for "
        + tool
        + " "
        + json.dumps(arguments, sort_keys=True)
        + ":\n"
        + json.dumps(result, sort_keys=True)
        + "\nChoose your next action. Return one JSON object."
    )


def _usage_counts(events: List[Dict[str, Any]]) -> Dict[str, Optional[int]]:
    aliases = {
        "input_tokens": ("input", "inputTokens", "prompt_tokens", "promptTokens"),
        "output_tokens": (
            "output",
            "outputTokens",
            "completion_tokens",
            "completionTokens",
        ),
        "cache_read_tokens": (
            "cacheRead",
            "cache_read_input_tokens",
            "cacheReadTokens",
        ),
    }
    found: Dict[str, Optional[int]] = {
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
    }
    seen = set()
    for event in events:
        normalized = {}
        for target, keys in aliases.items():
            for key in keys:
                value = event.get(key)
                if isinstance(value, (int, float)):
                    normalized[target] = int(value)
                    break
        signature = tuple(sorted(normalized.items()))
        if not signature or signature in seen:
            continue
        seen.add(signature)
        for target, value in normalized.items():
            found[target] = (found[target] or 0) + value
    return found


def _model_usage_from_stats(
    payload: Dict[str, Any], model_id: str
) -> Optional[Dict[str, Any]]:
    for row in payload.get("models", []):
        model = row.get("model", {})
        if model.get("id") != model_id or model.get("providerID") != "opencode-go":
            continue
        tokens = row.get("tokens", {})
        cache = tokens.get("cache", {})
        return {
            "input_tokens": int(tokens.get("input", 0)),
            "output_tokens": int(tokens.get("output", 0)),
            "reasoning_tokens": int(tokens.get("reasoning", 0)),
            "cache_read_tokens": int(cache.get("read", 0)),
            "cache_write_tokens": int(cache.get("write", 0)),
            "provider_cost_usd": float(row.get("cost", 0.0)),
        }
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "provider_cost_usd": 0.0,
    }


def _all_model_usage_from_stats(payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    usage_by_model = {}
    for row in payload.get("models", []):
        model = row.get("model", {})
        if model.get("providerID") != "opencode-go":
            continue
        model_id = model.get("id")
        if not isinstance(model_id, str):
            continue
        usage = _model_usage_from_stats({"models": [row]}, model_id)
        if usage is not None:
            usage_by_model[model_id] = usage
    return usage_by_model


def _read_all_project_usage(
    executable: str, project_root: Path
) -> Optional[Dict[str, Dict[str, Any]]]:
    completed = subprocess.run(
        [
            executable,
            "stats",
            "--project",
            ".",
            "--models",
            "--cost",
            "--json",
        ],
        cwd=str(project_root),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return None
    return _all_model_usage_from_stats(payload)


def _read_project_model_usage(
    executable: str, model_id: str, project_root: Path
) -> Optional[Dict[str, Any]]:
    completed = subprocess.run(
        [
            executable,
            "stats",
            "--project",
            ".",
            "--models",
            "--cost",
            "--json",
        ],
        cwd=str(project_root),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return None
    return _model_usage_from_stats(payload, model_id)


def _usage_delta(
    before: Dict[str, Any], after: Dict[str, Any]
) -> Dict[str, Any]:
    delta = {}
    for key in before:
        if key == "provider_cost_usd":
            delta[key] = max(0.0, float(after.get(key, 0.0)) - float(before[key]))
        else:
            delta[key] = max(0, int(after.get(key, 0)) - int(before[key]))
    return delta


def run_episode(
    scenario: Scenario,
    seed: int,
    model: ModelSpec,
    max_turns: int = 18,
    timeout_seconds: int = 180,
    executable: Optional[str] = None,
) -> Dict[str, Any]:
    opencode = executable or shutil.which("opencode")
    if not opencode:
        raise RuntimeError("OpenCode CLI not found. Install it or pass executable.")

    project_root = Path(__file__).resolve().parents[2]
    stats_before = _read_project_model_usage(opencode, model.id, project_root)
    city = City(scenario, seed=seed)
    session_id = "ses_" + uuid.uuid4().hex
    title = "city-forgets {} {}".format(scenario.id, seed)
    prompt = _initial_prompt(city)
    total_latency = 0.0
    usage_events: List[Dict[str, Any]] = []
    model_requests = 0
    malformed_outputs = 0
    finished_early = False
    version_result = subprocess.run(
        [opencode, "--version"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    opencode_version = version_result.stdout.strip() or "unknown"

    for turn in range(max_turns):
        command = [
            opencode,
            "run",
            "--model",
            "opencode-go/" + model.id,
            "--agent",
            "city-benchmark",
            "--format",
            "json",
            "--session",
            session_id,
        ]
        if turn == 0:
            command.extend(["--title", title, "--archived"])
        command.append(prompt)
        started = time.monotonic()
        completed = subprocess.run(
            command,
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        total_latency += time.monotonic() - started
        model_requests += 1
        response_text, event_usage, cli_errors = _extract_text(completed.stdout)
        usage_events.extend(event_usage)
        if completed.returncode != 0 or cli_errors:
            detail = "; ".join(cli_errors)
            raise RuntimeError(
                "OpenCode request failed for {}: {}".format(
                    model.id,
                    detail or completed.stderr.strip() or response_text or "no error text",
                )
            )
        try:
            action = parse_action(response_text)
        except ValueError as error:
            malformed_outputs += 1
            prompt = _followup_prompt(
                "invalid_response",
                {},
                {"ok": False, "code": "invalid_agent_output", "detail": str(error)},
            )
            continue
        if "final" in action:
            finished_early = True
            break
        result = city.call_tool(action["tool"], action["arguments"])
        prompt = _followup_prompt(action["tool"], action["arguments"], result)
        if city.done:
            break

    # Continue the fixed soak without further interventions.
    while not city.done:
        city.advance()

    result = evaluate(city)
    stats_after = _read_project_model_usage(opencode, model.id, project_root)
    if stats_before is not None and stats_after is not None:
        usage = _usage_delta(stats_before, stats_after)
        usage_source = "opencode project stats delta"
    else:
        usage = _usage_counts(usage_events)
        usage_source = "opencode JSON events"
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    cache_tokens = usage.get("cache_read_tokens") or 0
    result.update(
        {
            "model_id": model.id,
            "model_name": model.name,
            "opencode_session_id": session_id,
            "provider_id": "opencode-go",
            "opencode_version": opencode_version,
            "catalog_snapshot_date": "2026-12-08",
            "go_monthly_allowance": model.go_monthly_allowance,
            "go_plus_monthly_allowance": model.go_plus_monthly_allowance,
            "teams_monthly_allowance": model.teams_monthly_allowance,
            "model_requests": model_requests,
            "malformed_outputs": malformed_outputs,
            "finished_early": finished_early,
            "latency_seconds": round(total_latency, 3),
            "usage": usage,
            "usage_source": usage_source,
            "usage_events": usage_events,
            "provider_cost_usd": usage.get("provider_cost_usd"),
            "list_price_estimate_usd": (
                model.estimate_cost(
                    input_tokens,
                    output_tokens,
                    cache_tokens,
                    usage.get("cache_write_tokens") or 0,
                )
                if input_tokens is not None and output_tokens is not None
                else None
            ),
        }
    )
    return result
