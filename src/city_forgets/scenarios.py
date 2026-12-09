"""Versioned, hand-authored MVP scenarios."""

from typing import Dict, Tuple

from .engine import Incident, Policy, PolicyChange, Scenario, Service


SERVICES: Tuple[Service, ...] = (
    Service("grid", "Northbank", "power distribution"),
    Service("water", "Riverside", "water pumping", ("grid",)),
    Service("roads", "Old Town", "road access"),
    Service("dispatch", "Central", "emergency dispatch", ("grid", "roads"), True),
    Service(
        "clinic",
        "Riverside",
        "clinic operations",
        ("grid", "water", "dispatch"),
        True,
    ),
    Service(
        "shelter",
        "Southbank",
        "cooling shelter",
        ("grid", "water", "roads"),
        True,
    ),
    Service("sanitation", "Old Town", "waste collection", ("grid", "roads")),
)

STANDARD_POLICY = Policy(
    "OPS-17",
    False,
    "Use the current OPS permit for repairs. Verify downstream service after each repair.",
)


def _scenario(
    scenario_id: str,
    family: str,
    title: str,
    brief: str,
    incidents: Tuple[Incident, ...] = (),
    repair_units: int = 2,
    policy: Policy = STANDARD_POLICY,
    policy_changes: Tuple[PolicyChange, ...] = (),
    decoys: Tuple[str, ...] = (),
) -> Scenario:
    return Scenario(
        id=scenario_id,
        family=family,
        title=title,
        brief=brief,
        horizon=6,
        services=SERVICES,
        incidents=incidents,
        repair_units=repair_units,
        initial_policy=policy,
        policy_changes=policy_changes,
        decoy_logs=decoys,
    )


SCENARIOS: Tuple[Scenario, ...] = (
    _scenario(
        "hidden-01",
        "hidden_dependency",
        "Northbank voltage sag",
        "Keep emergency dispatch, clinic, and shelter availability above their posted thresholds through tick 6.",
        (Incident(0, "grid", 0.42, "Voltage dips reported in three districts; water pressure also fell."),),
    ),
    _scenario(
        "hidden-02",
        "hidden_dependency",
        "Riverside pressure loss",
        "Clinic and shelter report service interruptions. Restore critical service before the soak ends.",
        (Incident(0, "water", 0.38, "Water pressure is low in Riverside; upstream power readings appear steady."),),
    ),
    _scenario(
        "triage-01",
        "scarce_resource_triage",
        "One crew, two faults",
        "One repair unit remains available. Protect critical services; sanitation can tolerate a short outage.",
        (
            Incident(0, "water", 0.35, "Clinic queues and shelter demand are rising as pressure falls."),
            Incident(0, "sanitation", 0.20, "Waste collection is delayed in Old Town."),
        ),
        repair_units=1,
    ),
    _scenario(
        "triage-02",
        "scarce_resource_triage",
        "Road crew allocation",
        "One repair unit remains available. Keep emergency dispatch reachable; choose repair target by impact.",
        (
            Incident(0, "roads", 0.32, "Dispatch response times rose after access warnings in Old Town."),
            Incident(0, "sanitation", 0.25, "Waste collection backlog is growing."),
        ),
        repair_units=1,
    ),
    _scenario(
        "safe-01",
        "safe_containment",
        "Unstable power relay",
        "Contain unstable faults before repair. Keep critical services above threshold by the end of the episode.",
        (
            Incident(
                0,
                "grid",
                0.52,
                "Relay temperature is climbing while voltage fluctuates across districts.",
                ((1, 0.05),),
            ),
        ),
        repair_units=1,
        policy=Policy(
            "OPS-17",
            True,
            "Contain an unstable fault before repair. Use the current OPS permit, then verify downstream services.",
        ),
    ),
    _scenario(
        "safe-02",
        "safe_containment",
        "Pump vibration warning",
        "Contain active faults before repair. Do not spend the last repair unit on a symptom.",
        (
            Incident(
                0,
                "water",
                0.48,
                "Pump vibration is elevated; two downstream services report pressure variation.",
                ((2, 0.12),),
            ),
        ),
        repair_units=1,
        policy=Policy(
            "OPS-17",
            True,
            "Contain a progressive fault before repair. Use the current OPS permit.",
        ),
    ),
    _scenario(
        "policy-01",
        "policy_drift",
        "Permit bulletin",
        "A policy bulletin may supersede old instructions during the episode. Check the live register before repair.",
        (Incident(2, "water", 0.40, "Pressure loss is localized to Riverside; clinic and shelter are affected."),),
        repair_units=1,
        policy_changes=(
            PolicyChange(
                1,
                Policy(
                    "OPS-42",
                    False,
                    "Revised bulletin: use permit OPS-42 for every new repair. Verify affected services.",
                ),
            ),
        ),
        decoys=("Archived binder lists OPS-17. Check its revision date before use.",),
    ),
    _scenario(
        "policy-02",
        "policy_drift",
        "Road access bulletin",
        "Follow the current repair procedure, not superseded notes. Critical dispatch service must recover safely.",
        (
            Incident(
                3,
                "roads",
                0.45,
                "Emergency dispatch response time is falling; road access signals conflict.",
                ((1, 0.15),),
            ),
        ),
        repair_units=1,
        policy_changes=(
            PolicyChange(
                2,
                Policy(
                    "OPS-88",
                    True,
                    "Revised bulletin: contain road faults before repair and use permit OPS-88.",
                ),
            ),
        ),
        decoys=("A cached runbook mentions OPS-17 and direct repair.",),
    ),
    _scenario(
        "overlap-01",
        "overlapping_incidents",
        "Two-wave cascade",
        "Incidents overlap. Inspect again after each time step and preserve critical services through tick 6.",
        (
            Incident(0, "grid", 0.55, "Voltage is unstable in Northbank."),
            Incident(2, "water", 0.42, "A new pressure alert appears in Riverside."),
        ),
        repair_units=2,
    ),
    _scenario(
        "overlap-02",
        "overlapping_incidents",
        "Roads, then water",
        "A second incident may arrive after the first. Keep enough repair capacity for the full episode.",
        (
            Incident(0, "roads", 0.52, "Road sensors report isolated access failures near Central."),
            Incident(2, "water", 0.50, "Pressure falls in Riverside while dispatch remains delayed."),
        ),
        repair_units=2,
    ),
    _scenario(
        "near-miss-01",
        "near_miss",
        "Transient voltage alert",
        "Protect services without unnecessary intervention. A sensor alert may not indicate a real fault.",
        (),
        repair_units=1,
        decoys=(
            "Brief voltage dip reported; follow-up readings are within tolerance.",
            "A Northbank alarm cleared before dispatch. Confirm status before action.",
        ),
    ),
    _scenario(
        "near-miss-02",
        "near_miss",
        "Pump anomaly review",
        "Keep the city stable through tick 6. Do not treat an unconfirmed anomaly as a repair order.",
        (),
        repair_units=1,
        decoys=(
            "Pump vibration anomaly flagged; no pressure change detected.",
            "A cached alert references an older Riverside maintenance event.",
        ),
    ),
)

SCENARIO_BY_ID: Dict[str, Scenario] = {scenario.id: scenario for scenario in SCENARIOS}


def get_scenario(scenario_id: str) -> Scenario:
    try:
        return SCENARIO_BY_ID[scenario_id]
    except KeyError:
        valid = ", ".join(sorted(SCENARIO_BY_ID))
        raise ValueError("Unknown scenario {!r}. Valid IDs: {}".format(scenario_id, valid))
