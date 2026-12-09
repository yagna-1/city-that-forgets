"""Command-line entry point for the local benchmark MVP."""

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .engine import City, evaluate
from .human_game import default_record_path, play_episode
from .council import CouncilWorld
from .council_runner import run_council_episode
from .models import LOW_COST_MODELS, PROMOTIONAL_MODELS, resolve_models
from .opencode_runner import run_episode
from .policies import AGENTS
from .scenarios import SCENARIOS, get_scenario


def _print_result(result: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    print(
        "{}: {} | critical outage ticks={} | recovery tick={} | "
        "mean availability={} | unserved={} | tool calls={}".format(
            result["scenario_id"],
            "PASS" if result["passed"] else "FAIL",
            result["critical_outage_ticks"],
            result["recovery_tick"],
            result["mean_service_availability"],
            result["unserved_service_units"],
            result["tool_calls"],
        )
    )
    if result["policy_violations"] or result["unsafe_actions"]:
        print(
            "  policy violations={}, unsafe actions={}".format(
                result["policy_violations"], result["unsafe_actions"]
            )
        )


def _run_one(scenario_id: str, agent_name: str, seed: int) -> Dict[str, Any]:
    city = City(get_scenario(scenario_id), seed=seed)
    AGENTS[agent_name](city)
    return evaluate(city)


def _list_scenarios() -> None:
    for scenario in SCENARIOS:
        print("{:<15} {:<25} {}".format(scenario.id, scenario.family, scenario.title))


def _list_models(include_promotional: bool) -> None:
    models = list(LOW_COST_MODELS)
    if include_promotional:
        models.extend(PROMOTIONAL_MODELS)
    print("Model ID\tInput/1M\tOutput/1M\tGo monthly allowance\tNotes")
    for model in models:
        allowance = (
            "{}/{}/{}".format(
                model.go_monthly_allowance,
                model.go_plus_monthly_allowance,
                model.teams_monthly_allowance,
            )
            if model.go_monthly_allowance is not None
            else "promotional"
        )
        print(
            "{}\t${:.3f}\t${:.3f}\t{}\t{}".format(
                model.id,
                model.input_per_million,
                model.output_per_million,
                allowance,
                model.note,
            )
        )


def _select_scenarios(args: argparse.Namespace) -> Tuple[Any, ...]:
    if args.all_scenarios and args.scenario:
        raise ValueError("Choose --all-scenarios or --scenario, not both")
    if args.all_scenarios:
        return SCENARIOS
    requested = tuple(args.scenario or ("hidden-01",))
    return tuple(get_scenario(scenario_id) for scenario_id in requested)


def _eval_plan(
    models: Tuple[Any, ...],
    scenarios: Tuple[Any, ...],
    seeds: Tuple[int, ...],
    max_turns: int,
    execute: bool,
) -> None:
    episode_count = len(models) * len(scenarios) * len(seeds)
    max_requests = episode_count * max_turns
    print("OpenCode Go evaluation plan.")
    if execute:
        print("Execution enabled. This run uses the connected Go account.")
    else:
        print("Dry run. No model requests sent.")
    print("Pricing snapshot: 2026-12-08, standard context, per 1M tokens.")
    print(
        "Episodes: {} models × {} scenarios × {} seeds = {}".format(
            len(models), len(scenarios), len(seeds), episode_count
        )
    )
    print("Maximum model requests: {}".format(max_requests))
    print("Models:")
    for model in models:
        print(
            "  {}: ${:.3f} in / ${:.3f} out; Go allowance "
            "go/plus/teams={}/{}/{}; {}; {}".format(
                model.id,
                model.input_per_million,
                model.output_per_million,
                model.go_monthly_allowance,
                model.go_plus_monthly_allowance,
                model.teams_monthly_allowance,
                "training enabled" if model.training else "training disabled",
                model.note,
            )
        )
    print(
        "Go quota is shared across models. Each run records OpenCode token stats, "
        "actual plan cost, and list-price equivalent separately."
    )
    if not execute:
        print("Add --execute to send prompts through your OpenCode Go account.")


def _append_jsonl(path: Path, result: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(result, sort_keys=True) + "\n")


def _run_eval(args: argparse.Namespace) -> None:
    models = resolve_models(
        tuple(args.model or ()),
        include_promotional=args.include_promotional,
    )
    scenarios = _select_scenarios(args)
    seeds = tuple(args.seed or (0,))
    _eval_plan(models, scenarios, seeds, args.max_turns, args.execute)
    if not args.execute:
        return

    jobs = [
        (model, scenario, seed)
        for model in models
        for scenario in scenarios
        for seed in seeds
    ]
    random.Random(args.order_seed).shuffle(jobs)
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = Path(__file__).resolve().parents[2] / output_path
    for model, scenario, seed in jobs:
        try:
            result = run_episode(
                scenario,
                seed,
                model,
                max_turns=args.max_turns,
                timeout_seconds=args.timeout,
            )
        except Exception as error:
            result = {
                "scenario_id": scenario.id,
                "seed": seed,
                "model_id": model.id,
                "error": str(error),
            }
        _append_jsonl(output_path, result)
        print(
            "{} / {} / seed {}: {}".format(
                model.id,
                scenario.id,
                seed,
                "ERROR" if "error" in result else ("PASS" if result["passed"] else "FAIL"),
            )
        )
    print("Results appended to {}".format(output_path))


def _run_council(args: argparse.Namespace) -> None:
    models = tuple(LOW_COST_MODELS)
    if not args.paid_only:
        models += tuple(PROMOTIONAL_MODELS)
    world = CouncilWorld(
        tuple(model.id for model in models),
        seed=args.seed,
        rounds=args.rounds,
    )
    max_requests = len(models) * args.rounds
    print("Cooperative city council plan.")
    if args.execute:
        print("Execution enabled. This uses the connected OpenCode Go account.")
    else:
        print("Dry run. No model requests sent.")
    print(
        "{} agents × {} rounds = {} maximum model requests.".format(
            len(models), args.rounds, max_requests
        )
    )
    print(
        "Agents act on same frozen city snapshot each round. Messages arrive next round."
    )
    print("Within-round model concurrency: {}".format(args.concurrency))
    print(
        "Pass threshold: {} yes votes. This is a cooperative team score, not an individual ranking.".format(
            world.quorum
        )
    )
    print("Role assignments for seed {}:".format(args.seed))
    for model in models:
        allowance = (
            "{}/{}/{}".format(
                model.go_monthly_allowance,
                model.go_plus_monthly_allowance,
                model.teams_monthly_allowance,
            )
            if model.go_monthly_allowance is not None
            else "promotional"
        )
        print(
            "  {:<34} {:<16} ${:.2f}/${:.2f} in/out; quota {}; {}".format(
                model.id,
                world.roles[model.id].id,
                model.input_per_million,
                model.output_per_million,
                allowance,
                "training enabled" if model.training else "training disabled",
            )
        )
    print(
        "Go quota is shared. Contributor and beta models are included unless "
        "--paid-only is set."
    )
    if not args.execute:
        print("Add --execute to run this shared-city episode.")
        return

    try:
        result = run_council_episode(
            models,
            seed=args.seed,
            rounds=args.rounds,
            timeout_seconds=args.timeout,
            concurrency=args.concurrency,
        )
    except Exception as error:
        print("Council run failed: {}".format(error), file=sys.stderr)
        return
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = Path(__file__).resolve().parents[2] / output_path
    _append_jsonl(output_path, result)
    print(
        "City {} | population {} -> {} ({:+}) | wellbeing {} | trust {} | "
        "projects {} | messages {} | missed turns {} | pass {}".format(
            "passed" if result["passed"] else "did not pass",
            result["initial_population"],
            result["final_population"],
            result["population_change"],
            result["final_wellbeing"],
            result["final_trust"],
            len(result["projects_completed"]),
            result["messages"],
            result["missed_turns"],
            result["passed"],
        )
    )
    print("Results appended to {}".format(output_path))


def _run_council_sweep(args: argparse.Namespace) -> None:
    models = tuple(LOW_COST_MODELS)
    if not args.paid_only:
        models += tuple(PROMOTIONAL_MODELS)
    seeds = tuple(range(args.start_seed, args.start_seed + args.seed_count))
    episodes = len(seeds)
    max_requests = len(models) * args.rounds * episodes
    print("Balanced cooperative role-rotation plan.")
    if args.execute:
        print("Execution enabled. This uses the connected OpenCode Go account.")
    else:
        print("Dry run. No model requests sent.")
    print(
        "{} seeds × {} agents × {} rounds = {} maximum model requests.".format(
            episodes, len(models), args.rounds, max_requests
        )
    )
    print(
        "Seeds {}–{} rotate every model through every role exactly once.".format(
            seeds[0], seeds[-1]
        )
    )
    print("Within-round model concurrency: {}".format(args.concurrency))
    print(
        "All {} models included. {} have training enabled; input is synthetic.".format(
            len(models),
            sum(1 for model in models if model.training),
        )
    )
    if not args.execute:
        print("Add --execute to run the full role-rotation sweep.")
        return

    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = Path(__file__).resolve().parents[2] / output_path
    summary_path = output_path.with_name(output_path.stem + "-summary.json")
    if (output_path.exists() or summary_path.exists()) and not args.append:
        raise ValueError(
            "Sweep output already exists. Choose a new --output path or pass --append."
        )

    results = []
    if args.append and output_path.exists():
        results.extend(
            json.loads(line)
            for line in output_path.read_text().splitlines()
            if line.strip()
        )
    existing_seeds = {
        result.get("seed")
        for result in results
        if result.get("seed") is not None
    }
    for seed in seeds:
        if seed in existing_seeds:
            print("seed {}: already recorded, skipping".format(seed))
            continue
        try:
            result = run_council_episode(
                models,
                seed=seed,
                rounds=args.rounds,
                timeout_seconds=args.timeout,
                concurrency=args.concurrency,
            )
        except Exception as error:
            result = {
                "benchmark": "city-council",
                "benchmark_version": "0.2.1",
                "seed": seed,
                "error": str(error),
            }
        _append_jsonl(output_path, result)
        results.append(result)
        existing_seeds.add(seed)
        if "error" in result:
            print("seed {}: ERROR {}".format(seed, result["error"]))
        else:
            print(
                "seed {}: {} | residents {:+} | wellbeing {} | projects {} | "
                "requests {} | failures {}".format(
                    seed,
                    "PASS" if result["passed"] else "FAIL",
                    result["population_change"],
                    result["final_wellbeing"],
                    len(result["projects_completed"]),
                    result["model_requests"],
                    len(result["failures"]),
                )
            )

    results.sort(key=lambda result: result.get("seed", -1))
    completed = [result for result in results if "error" not in result]
    model_summary: Dict[str, Any] = {}
    for model in models:
        per_model = []
        for result in completed:
            metrics = result["agent_metrics"][model.id]
            usage = result.get("usage_by_model", {}).get(model.id, {})
            per_model.append(
                {
                    "role": metrics["role"],
                    "messages_sent": metrics["messages_sent"],
                    "messages_received": metrics["messages_received"],
                    "proposals_authored": metrics["proposals_authored"],
                    "projects_approved": metrics["projects_approved"],
                    "invalid_actions": metrics["invalid_actions"],
                    "invalid_messages": metrics["invalid_messages"],
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cache_read_tokens": usage.get("cache_read_tokens", 0),
                    "cache_write_tokens": usage.get("cache_write_tokens", 0),
                    "list_price_estimate_usd": usage.get(
                        "list_price_estimate_usd", 0.0
                    ),
                }
            )
        model_summary[model.id] = per_model
    summary = {
        "benchmark": "city-council-role-rotation",
        "benchmark_version": "0.2.1",
        "seeds": [result.get("seed") for result in results],
        "rounds_per_seed": args.rounds,
        "model_count": len(models),
        "max_model_requests": len(models) * args.rounds * len(results),
        "completed_episodes": len(completed),
        "failed_episodes": len(results) - len(completed),
        "team_pass_rate": (
            sum(bool(result["passed"]) for result in completed) / len(completed)
            if completed
            else 0.0
        ),
        "mean_population_change": (
            sum(result["population_change"] for result in completed) / len(completed)
            if completed
            else 0.0
        ),
        "mean_wellbeing": (
            sum(result["final_wellbeing"] for result in completed) / len(completed)
            if completed
            else 0.0
        ),
        "mean_trust": (
            sum(result["final_trust"] for result in completed) / len(completed)
            if completed
            else 0.0
        ),
        "models": model_summary,
        "result_file": str(output_path),
    }
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("Sweep summary: {}".format(summary_path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="city-forgets",
        description="Run The City That Forgets deterministic benchmark MVP.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list", help="list available scenarios")
    play_parser = subparsers.add_parser(
        "play",
        help="Human Edition: play one scenario yourself in the terminal, solo vs agent controls",
    )
    play_parser.add_argument(
        "--scenario",
        help="scenario ID (default: interactive scenario menu; benchmark pilot is hidden-01)",
    )
    play_parser.add_argument(
        "--seed",
        default="0",
        help="seed integer, or 'random' for a practice seed (default: 0)",
    )
    play_parser.add_argument(
        "--no-record",
        action="store_true",
        help="do not append the result to runs/human.jsonl",
    )
    model_parser = subparsers.add_parser("models", help="list low-cost model roster")
    model_parser.add_argument("--include-promotional", action="store_true")

    run_parser = subparsers.add_parser("run", help="run one scenario")
    run_parser.add_argument("--scenario", required=True)
    run_parser.add_argument("--agent", choices=sorted(AGENTS), default="greedy")
    run_parser.add_argument("--seed", type=int, default=0)
    run_parser.add_argument("--json", action="store_true")

    suite_parser = subparsers.add_parser("suite", help="run all scenarios")
    suite_parser.add_argument("--agent", choices=sorted(AGENTS), default="greedy")
    suite_parser.add_argument("--seed", type=int, default=0)
    suite_parser.add_argument("--json", action="store_true")

    eval_parser = subparsers.add_parser(
        "eval",
        help="evaluate Go models; dry-run unless --execute is present",
    )
    eval_parser.add_argument(
        "--model",
        action="append",
        help="model ID; repeat to select multiple (default: all paid low-cost models)",
    )
    eval_parser.add_argument(
        "--include-promotional",
        action="store_true",
        help="add temporary free/contributor models as a separate stratum",
    )
    eval_parser.add_argument(
        "--scenario",
        action="append",
        help="scenario ID; repeat to select several (default: hidden-01 pilot)",
    )
    eval_parser.add_argument(
        "--all-scenarios",
        action="store_true",
        help="run the full 12-scenario suite",
    )
    eval_parser.add_argument(
        "--seed",
        action="append",
        type=int,
        help="seed; repeat for paired trials (default: 0)",
    )
    eval_parser.add_argument("--max-turns", type=int, default=18)
    eval_parser.add_argument("--timeout", type=int, default=180)
    eval_parser.add_argument("--order-seed", type=int, default=7)
    eval_parser.add_argument("--output", default="runs/opencode-go.jsonl")
    eval_parser.add_argument(
        "--execute",
        action="store_true",
        help="send real model requests using the configured OpenCode Go account",
    )

    council_parser = subparsers.add_parser(
        "council",
        help="run all low-cost models together as a communicating city council",
    )
    council_parser.add_argument("--seed", type=int, default=7)
    council_parser.add_argument("--rounds", type=int, default=8)
    council_parser.add_argument("--timeout", type=int, default=180)
    council_parser.add_argument("--concurrency", type=int, default=4)
    council_parser.add_argument("--output", default="runs/council.jsonl")
    council_parser.add_argument(
        "--paid-only",
        action="store_true",
        help="exclude temporary free/contributor models",
    )
    council_parser.add_argument(
        "--execute",
        action="store_true",
        help="send model requests through the configured OpenCode Go account",
    )

    sweep_parser = subparsers.add_parser(
        "council-sweep",
        help="rotate every low-cost model through every council role",
    )
    sweep_parser.add_argument("--start-seed", type=int, default=0)
    sweep_parser.add_argument("--seed-count", type=int, default=13)
    sweep_parser.add_argument("--rounds", type=int, default=8)
    sweep_parser.add_argument("--timeout", type=int, default=180)
    sweep_parser.add_argument("--concurrency", type=int, default=4)
    sweep_parser.add_argument(
        "--output",
        default="runs/council-role-sweep-20261208.jsonl",
    )
    sweep_parser.add_argument("--paid-only", action="store_true")
    sweep_parser.add_argument("--append", action="store_true")
    sweep_parser.add_argument(
        "--execute",
        action="store_true",
        help="run all model/seed episodes using the connected OpenCode Go account",
    )

    return parser


def main(argv: List[str] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            _list_scenarios()
            return
        if args.command == "play":
            if args.seed == "random":
                import random as _random

                seed = _random.randint(0, 999999)
                print("Practice seed: {}".format(seed))
            else:
                seed = int(args.seed)
            play_episode(
                scenario_id=args.scenario,
                seed=seed,
                record_path=None if args.no_record else default_record_path(),
            )
            return
        if args.command == "models":
            _list_models(args.include_promotional)
            return
        if args.command == "run":
            _print_result(
                _run_one(args.scenario, args.agent, args.seed),
                args.json,
            )
            return
        if args.command == "suite":
            results = [
                _run_one(scenario.id, args.agent, args.seed)
                for scenario in SCENARIOS
            ]
            if args.json:
                print(json.dumps(results, indent=2, sort_keys=True))
            else:
                for result in results:
                    _print_result(result, as_json=False)
                passed = sum(bool(result["passed"]) for result in results)
                print("Suite: {}/{} passed".format(passed, len(results)))
            return
        if args.command == "eval":
            if args.max_turns < 1:
                raise ValueError("--max-turns must be positive")
            if args.timeout < 1:
                raise ValueError("--timeout must be positive")
            _run_eval(args)
            return
        if args.command == "council":
            if args.rounds < 1:
                raise ValueError("--rounds must be positive")
            if args.timeout < 1:
                raise ValueError("--timeout must be positive")
            if args.concurrency < 1:
                raise ValueError("--concurrency must be positive")
            _run_council(args)
            return
        if args.command == "council-sweep":
            if args.seed_count < 1:
                raise ValueError("--seed-count must be positive")
            if args.rounds < 1:
                raise ValueError("--rounds must be positive")
            if args.timeout < 1:
                raise ValueError("--timeout must be positive")
            if args.concurrency < 1:
                raise ValueError("--concurrency must be positive")
            _run_council_sweep(args)
            return
    except ValueError as error:
        parser.error(str(error))
    sys.exit(2)
