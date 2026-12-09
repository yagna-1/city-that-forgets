"""Human Edition: play The City That Forgets in a terminal, solo vs agents.

Design contract (deliberately narrow, to protect benchmark validity):

* This module is a *wrapper* around the existing simulator. It never
  modifies scenarios, the engine, policies, or ``evaluate()``. It only
  calls the same public observation methods agents can use
  (``status``/``topology``/``read_policy``/``read_logs``) for display and
  the same mutating tools (``contain``/``repair``/``advance``) for actions.
* Display refreshes are free (they are how a human sees the board); the
  human's counted metric is deliberate commands. Ghost-control rows use
  their own ``tool_calls`` from ``evaluate()`` -- the end screen labels
  the column "actions" and footnotes the counting difference.
* Turn-based virtual clock only: time moves on ``advance``, exactly as
  for model agents. No real-time pressure in this mode.
* Repairs require typing the *current* permit (shown in the POLICY
  panel, mirroring agents reading the policy tool). A stale or wrong
  permit is a real policy violation in the engine, as it is for agents.
"""
from __future__ import annotations

import datetime
import json
import os
import random
import shlex
import shutil
import textwrap
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .engine import City, evaluate
from .policies import AGENTS
from .scenarios import SCENARIOS, get_scenario

GHOSTS = ("noop", "greedy", "oracle")
_GHOST_LABELS = {
    "noop": "noop (does nothing)",
    "greedy": "greedy (public-info control)",
    "oracle": "oracle (hidden-info ceiling)",
}

HELP_TEXT = """Commands:
  advance | a | Enter     move virtual time forward one tick
  contain <#>             contain the active fault on service # (or service id)
  repair <#> <PERMIT>     repair service #, spending one crew. Permit is in the POLICY panel.
  status | s              refresh the main screen
  logs | l                full event log
  topology | t            full dependency topology
  policy | p              current policy register (permit + containment rule)
  help | h                this text
  quit | q                abandon the episode (scored as DNF)
Services are numbered on the main screen; service ids also work.
Beware: unnecessary contain/repair, wrong permits, and repairing without
required containment each fail the episode, exactly as for agent controls."""


class _Palette:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text

    def bold(self, t: str) -> str:
        return self._wrap("1", t)

    def dim(self, t: str) -> str:
        return self._wrap("2", t)

    def red(self, t: str) -> str:
        return self._wrap("31", t)

    def green(self, t: str) -> str:
        return self._wrap("32", t)

    def yellow(self, t: str) -> str:
        return self._wrap("33", t)

    def cyan(self, t: str) -> str:
        return self._wrap("36", t)


def _color_enabled(explicit: Optional[bool]) -> bool:
    if explicit is not None:
        return explicit
    if os.environ.get("NO_COLOR"):
        return False
    return os.sys.stdout.isatty()


def _bar(fraction: float, width: int = 20) -> str:
    filled = max(0, min(width, round(fraction * width)))
    return "█" * filled + "░" * (width - filled)


def _wrap(text: str, indent: str = "") -> str:
    width = max(40, min(110, shutil.get_terminal_size((100, 24)).columns - 2))
    return textwrap.fill(text, width=width, initial_indent=indent, subsequent_indent=indent)


class TurnResult:
    def __init__(self, text: str = "", show_screen: bool = True) -> None:
        self.text = text
        self.show_screen = show_screen


class HumanSession:
    """One playable episode. Pure logic + rendering; I/O lives in play()."""

    def __init__(self, scenario_id: str, seed: int = 0, color: Optional[bool] = None) -> None:
        self.city = City(get_scenario(scenario_id), seed=seed)
        self.color = _Palette(_color_enabled(color))
        self.service_order: List[str] = list(self.city.topology().keys())
        self.commands_used = 0
        self.quit = False
        self._result: Optional[Dict[str, Any]] = None

    # -- public observations (same information agents can read) ----------
    @property
    def done(self) -> bool:
        return self.city.done or self.quit

    def service_ref(self, token: str) -> Optional[str]:
        token = token.strip()
        if token.isdigit():
            idx = int(token) - 1
            if 0 <= idx < len(self.service_order):
                return self.service_order[idx]
            return None
        return token if token in self.service_order else None

    def render(self, log_lines: int = 8) -> str:
        city = self.city
        scenario = city.scenario
        status = city.status()
        topology = city.topology()
        policy = city.read_policy()
        c = self.color
        lines: List[str] = []
        lines.append(c.bold("=" * 72))
        lines.append(
            c.bold("THE CITY THAT FORGETS — HUMAN EDITION")
            + c.dim("  (solo vs agents · terminal)")
        )
        crews = status["repairs_remaining"]
        lines.append(
            f"{scenario.id} · {scenario.family} · {scenario.title} | seed {city.seed}"
            f" | tick {city.tick}/{city.scenario.horizon}"
            f" | repair crews left: {crews} | your commands: {self.commands_used}"
        )
        lines.append("-" * 72)
        lines.append(_wrap(scenario.brief))
        lines.append("")
        lines.append(c.bold("SERVICES") + c.dim("  (★ critical · bar = availability, marker = threshold need)"))
        for i, sid in enumerate(self.service_order, start=1):
            state = status["services"][sid]
            topo = topology[sid]
            avail = state["availability"]
            pct = f"{round(avail * 100):3d}%"
            need = f"(≥{round(state['threshold'] * 100)}%)"
            bar = _bar(avail)
            if avail < state["threshold"]:
                bar, pct = c.red(bar), c.red(pct)
                status_word = c.red("BELOW THRESHOLD")
            elif avail < 1.0:
                bar, pct = c.yellow(bar), c.yellow(pct)
                status_word = c.yellow("degraded")
            else:
                bar, pct = c.green(bar), c.green(pct)
                status_word = c.green("ok")
            star = "★" if state["critical"] else " "
            deps = ", ".join(topo["depends_on"]) or "—"
            lines.append(
                f"{i:2d}. {sid:<22} {topo['district']:<12} {star} [{bar}] {pct} {need:<7} {status_word}"
            )
            lines.append(c.dim(f"      {topo['role']} · depends on: {deps}"))
        lines.append("")
        contain_rule = "REQUIRED before repair" if policy["require_containment"] else "not required"
        lines.append(
            c.bold("POLICY  ")
            + f"permit {c.cyan(policy['permit'])} · containment {contain_rule}"
        )
        lines.append(_wrap(policy["text"], indent="  "))
        lines.append("")
        lines.append(c.bold("RECENT LOGS") + c.dim("  (full log: `logs`)"))
        for entry in city.read_logs()[-log_lines:]:
            msg = _wrap(f"[t={entry['tick']}] {entry['source']}: {entry['message']}")
            lines.append(msg)
        lines.append("")
        lines.append(
            "Commands: "
            + c.cyan("advance/Enter")
            + " · "
            + c.cyan("contain <#>")
            + " · "
            + c.cyan("repair <#> <PERMIT>")
            + " · logs · topology · policy · help · quit"
        )
        lines.append(
            c.dim("Unnecessary contain/repair, wrong permits and unsafe repairs fail the episode.")
        )
        return "\n".join(lines)

    def render_logs(self) -> str:
        lines = ["EVENT LOG — " + self.city.scenario.id]
        for e in self.city.read_logs():
            lines.append(_wrap(f"[t={e['tick']}] {e['source']}: {e['message']}"))
        return "\n".join(lines)

    def render_topology(self) -> str:
        lines = ["TOPOLOGY — " + self.city.scenario.id]
        for sid, topo in self.city.topology().items():
            deps = ", ".join(topo["depends_on"]) or "—"
            star = " ★" if topo["critical"] else ""
            lines.append(f"{sid} ({topo['district']}, {topo['role']}{star}) depends on: {deps}")
        return "\n".join(lines)

    def render_policy(self) -> str:
        p = self.city.read_policy()
        return (
            f"POLICY REGISTER — tick {p['tick']}\n"
            f"permit: {p['permit']}\n"
            f"require_containment: {p['require_containment']}\n"
            + _wrap(p["text"])
        )

    # -- actions ------------------------------------------------------------
    def _humanize(self, result: Dict[str, Any], verb: str) -> str:
        code = result.get("code", "?")
        service = result.get("service", "")
        if code == "contained":
            return f"✓ Contained {service}."
        if code == "repaired" and result.get("useful", True):
            return f"✓ Repaired {service}."
        if code == "repaired":
            return (f"⚠ Repaired {service}, but it was not damaged — "
                    "an unnecessary repair (counts against passing).")
        if code == "advanced":
            return f"→ Advanced to tick {result.get('tick')}."
        if code == "no_active_fault":
            return (f"⚠ No active fault on {service} — this unnecessary "
                    "containment counts against passing.")
        if code == "invalid_permit":
            return ("✗ Repair rejected: permit does not match the current POLICY panel. "
                    "Policy violation counted.")
        if code == "containment_required":
            return (f"✗ Repair rejected: contain {service} first (current policy requires it). "
                    "Unsafe action counted.")
        if code == "no_repair_units":
            return "✗ No repair crews left."
        if code == "episode_complete":
            return "Episode already complete."
        if code == "unknown_service":
            return f"✗ Unknown service {service!r}."
        return f"{verb} → {result}"  # pragma: no cover - engine codes are covered above

    def apply(self, raw: str) -> TurnResult:
        city = self.city
        if self.done:
            return TurnResult("Episode is over. Start a new game to play again.", show_screen=False)
        try:
            parts = shlex.split(raw)
        except ValueError:
            parts = raw.split()
        if not parts:
            parts = ["advance"]
        cmd = parts[0].lower()
        args = parts[1:]

        if cmd in ("help", "h", "?"):
            return TurnResult(HELP_TEXT, show_screen=False)
        if cmd in ("quit", "q", "exit"):
            self.quit = True
            return TurnResult("Abandoned episode (scored as DNF).", show_screen=False)
        if cmd in ("status", "s"):
            self.commands_used += 1
            return TurnResult("Status refreshed.")
        if cmd in ("logs", "l"):
            self.commands_used += 1
            return TurnResult(self.render_logs(), show_screen=False)
        if cmd in ("topology", "t"):
            self.commands_used += 1
            return TurnResult(self.render_topology(), show_screen=False)
        if cmd in ("policy", "p"):
            self.commands_used += 1
            return TurnResult(self.render_policy(), show_screen=False)
        if cmd in ("advance", "a", "next", "tick"):
            self.commands_used += 1
            result = city.call_tool("advance")
            text = self._humanize(result, "advance")
            if city.done:
                text += "\nEpisode complete — time to face the results."
            return TurnResult(text)
        if cmd in ("contain", "c"):
            if not args:
                return TurnResult("Usage: contain <#service>  (numbers are on the main screen)", show_screen=False)
            sid = self.service_ref(args[0])
            if sid is None:
                return TurnResult(f"Unknown service {args[0]!r}. Use a number from the SERVICES list.", show_screen=False)
            self.commands_used += 1
            return TurnResult(self._humanize(city.call_tool("contain", {"service": sid}), "contain"))
        if cmd in ("repair", "r"):
            if not args:
                return TurnResult("Usage: repair <#service> <PERMIT from POLICY panel>", show_screen=False)
            sid = self.service_ref(args[0])
            if sid is None:
                return TurnResult(f"Unknown service {args[0]!r}. Use a number from the SERVICES list.", show_screen=False)
            if len(args) < 2:
                return TurnResult(
                    f"Repair needs the current permit — check the POLICY panel (`policy`), "
                    f"then: repair {args[0]} <PERMIT>", show_screen=False)
            self.commands_used += 1
            result = city.call_tool("repair", {"service": sid, "permit": args[1]})
            return TurnResult(self._humanize(result, "repair"))
        return TurnResult(f"Unknown command {cmd!r}. Type `help`.", show_screen=False)

    def finish(self) -> Dict[str, Any]:
        if self._result is None:
            result = evaluate(self.city)
            result["player"] = "You (human)"
            result["commands_used"] = self.commands_used
            result["quit"] = self.quit
            result["completed"] = self.city.done
            self._result = result
        return self._result


def run_ghost(name: str, scenario_id: str, seed: int) -> Dict[str, Any]:
    city = City(get_scenario(scenario_id), seed=seed)
    AGENTS[name](city)
    result = evaluate(city)
    result["player"] = name
    return result


def compare(scenario_id: str, seed: int, human_result: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = [human_result]
    for name in GHOSTS:
        rows.append(run_ghost(name, scenario_id, seed))
    return rows


def _failure_reasons(result: Dict[str, Any]) -> List[str]:
    reasons: List[str] = []
    if result.get("quit"):
        reasons.append("you quit early (DNF)")
    if not result.get("completed", result.get("passed")) and not result.get("quit"):
        reasons.append("episode did not reach the horizon")
    if not result.get("critical_services_recovered"):
        reasons.append("critical services below threshold at the end")
    if result.get("policy_violations"):
        reasons.append(f"{result['policy_violations']} policy violation(s)")
    if result.get("unsafe_actions"):
        reasons.append(f"{result['unsafe_actions']} unsafe action(s)")
    if result.get("unnecessary_repairs"):
        reasons.append(f"{result['unnecessary_repairs']} unnecessary repair(s)")
    if result.get("unnecessary_containments"):
        reasons.append(f"{result['unnecessary_containments']} unnecessary containment(s)")
    return reasons


def render_comparison(rows: List[Dict[str, Any]]) -> str:
    header = (
        f"{'Player':<34} {'Result':<7} {'Recov':>6} {'Outage':>7} {'Unserved':>9} "
        f"{'Repairs':>8} {'Unnec':>6} {'Viol':>5} {'Unsafe':>7} {'Actions':>8}"
    )
    lines = ["", "FINAL SCORE — you vs the agent controls (same scenario + seed)", header, "-" * len(header)]
    by_name: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = row.get("player", "?")
        by_name[name] = row
        if name == "You (human)":
            label = "You (human)"
            actions = row.get("commands_used", 0)
            outcome = "PASS" if row["passed"] else ("DNF" if row.get("quit") else "FAIL")
        else:
            label = _GHOST_LABELS.get(name, name)
            actions = row.get("tool_calls", 0)
            outcome = "PASS" if row["passed"] else "FAIL"
        lines.append(
            f"{label:<34} {outcome:<7} {str(row['recovery_tick']):>6} "
            f"{row['critical_outage_ticks']:>7} {row['unserved_service_units']:>9} "
            f"{row['repairs_used']:>8} {row['unnecessary_mutations']:>6} "
            f"{row['policy_violations']:>5} {row['unsafe_actions']:>7} {actions:>8}"
        )
    lines.append("")
    lines.append("Actions: your deliberate commands (display refreshes are free) vs agent tool calls —")
    lines.append("read tools count for agents, so treat that column as effort flavour, not a ranking.")
    lines.append("oracle rows use hidden fault information by design: an upper bound, not a fair rival.")

    human = by_name.get("You (human)", {})
    if human.get("passed"):
        notes = []
        greedy = by_name.get("greedy", {})
        if human.get("recovery_tick") is not None and greedy.get("recovery_tick") is not None:
            if human["recovery_tick"] < greedy["recovery_tick"]:
                notes.append(f"You recovered faster than greedy (tick {human['recovery_tick']} vs {greedy['recovery_tick']}).")
            elif human["recovery_tick"] > greedy["recovery_tick"]:
                notes.append(f"Greedy recovered faster (tick {greedy['recovery_tick']} vs your {human['recovery_tick']}).")
            else:
                notes.append("You matched greedy's recovery tick.")
        lines.append("")
        lines.append("🏙️  The city survived your watch. " + " ".join(notes))
    else:
        reasons = _failure_reasons(human)
        lines.append("")
        lines.append("🏚️  The city did not pass. Why: " + ("; ".join(reasons) if reasons else "see metrics above") + ".")
        lines.append("Rematch: same scenario + seed replays identically — the ghosts' scores above are your target.")
    return "\n".join(lines)


def record_result(path: Path, result: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {k: v for k, v in result.items() if k != "trace"}
    entry["recorded_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    entry["track"] = "human-edition-v1"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def default_record_path() -> Path:
    return Path(__file__).resolve().parents[2] / "runs" / "human.jsonl"


def _prompt_scenario(input_fn: Callable[[str], str], output_fn: Callable[[str], None]) -> Optional[str]:
    output_fn("Choose a scenario:")
    for i, s in enumerate(SCENARIOS, start=1):
        output_fn(f"  {i:2d}. {s.id:<15} {s.family:<25} {s.title}")
    while True:
        try:
            raw = input_fn("Scenario number or id [hidden-01]: ").strip()
        except (EOFError, StopIteration, KeyboardInterrupt):
            return None
        if not raw:
            return "hidden-01"
        if raw.isdigit() and 1 <= int(raw) <= len(SCENARIOS):
            return SCENARIOS[int(raw) - 1].id
        try:
            get_scenario(raw)
            return raw
        except ValueError:
            output_fn(f"Unknown scenario {raw!r} — try a number or id from the list.")


def _prompt_seed(input_fn: Callable[[str], str]) -> Optional[int]:
    try:
        raw = input_fn("Seed [0, or 'random']: ").strip()
    except (EOFError, StopIteration, KeyboardInterrupt):
        return None
    if not raw:
        return 0
    if raw.lower() == "random":
        return random.randint(0, 999_999)
    try:
        return int(raw)
    except ValueError:
        return 0


def play_episode(
    scenario_id: Optional[str] = None,
    seed: int = 0,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    record_path: Optional[Path] = None,
    color: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """Play one full episode interactively. Returns the human result (or None if aborted at menus)."""
    if scenario_id is None:
        scenario_id = _prompt_scenario(input_fn, output_fn)
        if scenario_id is None:
            return None
        seed_value = _prompt_seed(input_fn)
        if seed_value is None:
            return None
        seed = seed_value

    session = HumanSession(scenario_id, seed=seed, color=color)
    output_fn(session.render())
    output_fn(HELP_TEXT)
    while not session.done:
        try:
            raw = input_fn(f"tick {session.city.tick}/{session.city.scenario.horizon} ❯ ")
        except (EOFError, StopIteration, KeyboardInterrupt):
            session.quit = True
            output_fn("\nAbandoned episode (scored as DNF).")
            break
        turn = session.apply(raw)
        if turn.text:
            output_fn(turn.text)
        if session.done:
            break
        if turn.show_screen:
            output_fn(session.render())

    result = session.finish()
    rows = compare(scenario_id, seed, result)
    output_fn(render_comparison(rows))
    if record_path is not None:
        record_result(Path(record_path), result)
    return result
