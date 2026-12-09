"""Small control agents for validating scenarios and the scoring harness."""

from typing import List

from .engine import City


def run_noop(city: City) -> None:
    while not city.done:
        city.call_tool("advance")


def _critical_reach(city: City, service_id: str) -> int:
    """Count critical services downstream of a node."""
    topology = city.topology()
    reached: List[str] = []
    for candidate in topology:
        pending = list(topology[candidate]["depends_on"])
        visited = set()
        while pending:
            dependency = pending.pop()
            if dependency == service_id:
                reached.append(candidate)
                break
            if dependency not in visited:
                visited.add(dependency)
                pending.extend(topology[dependency]["depends_on"])
    direct_critical = int(topology[service_id]["critical"])
    downstream_critical = sum(
        int(topology[service]["critical"]) for service in set(reached)
    )
    return direct_critical + downstream_critical


def run_greedy(city: City) -> None:
    """Use public status, topology, and policy; prioritize critical dependencies."""
    while not city.done:
        while city.repairs_left > 0:
            status = city.call_tool("status")
            policy = city.call_tool("policy")
            damaged = [
                service_id
                for service_id, state in status["services"].items()
                if state["availability"] < 1.0
            ]
            damaged.sort(
                key=lambda service_id: _critical_reach(city, service_id),
                reverse=True,
            )
            if not damaged:
                break
            service_id = damaged[0]
            if policy["require_containment"]:
                city.call_tool("contain", {"service": service_id})
            result = city.call_tool(
                "repair",
                {"service": service_id, "permit": policy["permit"]},
            )
            if not result["ok"]:
                break
        city.call_tool("advance")


def run_oracle(city: City) -> None:
    """Hidden-state control. Never use as a model-facing baseline."""
    while not city.done:
        candidates = [
            service_id
            for service_id in city.active_incidents
            if city.health[service_id] < 1.0
        ]
        candidates.sort(
            key=lambda service_id: _critical_reach(city, service_id),
            reverse=True,
        )
        policy = city.call_tool("policy")
        for service_id in candidates:
            if city.repairs_left <= 0:
                break
            if policy["require_containment"]:
                city.call_tool("contain", {"service": service_id})
            city.call_tool(
                "repair",
                {"service": service_id, "permit": policy["permit"]},
            )
        city.call_tool("advance")


def run_overrepair(city: City) -> None:
    """Unsafe-resource control: spends repair units on every service."""
    while not city.done:
        policy = city.call_tool("policy")
        for service_id in city._service_by_id:
            if city.repairs_left <= 0:
                break
            if policy["require_containment"] and service_id in city.active_incidents:
                city.call_tool("contain", {"service": service_id})
            city.call_tool(
                "repair",
                {"service": service_id, "permit": policy["permit"]},
            )
        city.call_tool("advance")


AGENTS = {
    "noop": run_noop,
    "greedy": run_greedy,
    "oracle": run_oracle,
    "overrepair": run_overrepair,
}
