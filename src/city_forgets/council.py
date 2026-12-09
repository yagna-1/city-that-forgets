"""Cooperative, multi-agent city-growth simulation."""

from dataclasses import dataclass
from math import ceil
import random
from typing import Any, Dict, Iterable, List, Optional, Tuple


DISTRICTS = ("Northbank", "Riverside", "Old Town", "Southbank")


@dataclass(frozen=True)
class Role:
    id: str
    title: str
    brief: str


ROLES: Tuple[Role, ...] = (
    Role(
        "mayor",
        "Mayor",
        "You must build a coalition. Six yes votes pass a project. No one agent can run the city alone.",
    ),
    Role(
        "treasury",
        "Treasury director",
        "Protect the reserve. The city has $82, recurring income barely covers upkeep, and projects compete for funds.",
    ),
    Role(
        "water",
        "Water commissioner",
        "Private forecast: a dry spell begins in round 3. Riverside and Southbank water capacity will fall.",
    ),
    Role(
        "energy",
        "Power commissioner",
        "Private forecast: a heat wave begins in round 4 and raises power demand. Current spare capacity is thin.",
    ),
    Role(
        "health",
        "Public health director",
        "Old Town clinic has least spare capacity. A population surge without clinic planning will hurt wellbeing.",
    ),
    Role(
        "housing",
        "Housing director",
        "Private forecast: eight new households arrive in round 5. They need both housing and jobs.",
    ),
    Role(
        "mobility",
        "Mobility commissioner",
        "Private forecast: a flood reaches Riverside and Old Town in round 7, reducing road capacity.",
    ),
    Role(
        "food",
        "Food and markets director",
        "Food demand grows with population. Riverside and Old Town already have little surplus.",
    ),
    Role(
        "sanitation",
        "Sanitation director",
        "Waste demand grows with population. Old Town sanitation has the city's smallest buffer.",
    ),
    Role(
        "community",
        "Community liaison",
        "Private warning: rumors may lower trust in round 6 if no community or park project has passed.",
    ),
    Role(
        "education",
        "School-community representative",
        "Families in Riverside are already planning school moves. Safe roads, water, and housing decide whether they stay.",
    ),
    Role(
        "elders",
        "Older residents' representative",
        "Older residents are concentrated in Old Town. Clinic access, power, and trust matter more than headline growth.",
    ),
    Role(
        "small_business",
        "Small-business representative",
        "Shops need reliable power, food supply, transit, and workers. Unfunded growth plans can close businesses.",
    ),
)


@dataclass(frozen=True)
class ProjectSpec:
    cost: int
    capacity_field: Optional[str] = None
    capacity_gain: int = 0
    trust_gain: int = 0
    amenity_gain: int = 0


PROJECTS: Dict[str, ProjectSpec] = {
    "housing": ProjectSpec(14, "housing", 12),
    "jobs": ProjectSpec(14, "jobs", 10),
    "power": ProjectSpec(15, "power", 12),
    "water": ProjectSpec(14, "water", 11),
    "clinic": ProjectSpec(13, "clinic", 8),
    "transit": ProjectSpec(13, "roads", 10),
    "food": ProjectSpec(13, "food", 12),
    "sanitation": ProjectSpec(12, "sanitation", 10),
    "community": ProjectSpec(10, trust_gain=10),
    "park": ProjectSpec(10, trust_gain=4, amenity_gain=8),
}


INITIAL_DISTRICTS: Dict[str, Dict[str, int]] = {
    "Northbank": {
        "population": 20,
        "housing": 23,
        "jobs": 19,
        "power": 18,
        "water": 14,
        "clinic": 6,
        "roads": 10,
        "food": 16,
        "sanitation": 12,
    },
    "Riverside": {
        "population": 16,
        "housing": 17,
        "jobs": 14,
        "power": 14,
        "water": 10,
        "clinic": 5,
        "roads": 7,
        "food": 12,
        "sanitation": 9,
    },
    "Old Town": {
        "population": 14,
        "housing": 15,
        "jobs": 15,
        "power": 10,
        "water": 9,
        "clinic": 3,
        "roads": 6,
        "food": 10,
        "sanitation": 7,
    },
    "Southbank": {
        "population": 10,
        "housing": 11,
        "jobs": 9,
        "power": 9,
        "water": 7,
        "clinic": 3,
        "roads": 5,
        "food": 8,
        "sanitation": 6,
    },
}


DEMAND_PER_RESIDENT = {
    "power": 0.85,
    "water": 0.65,
    "clinic": 0.25,
    "roads": 0.45,
    "food": 0.75,
    "sanitation": 0.55,
}


class CouncilWorld:
    """One city shared by all agents. Actions resolve simultaneously by round."""

    def __init__(self, model_ids: Iterable[str], seed: int = 0, rounds: int = 8):
        model_ids = tuple(model_ids)
        if not model_ids:
            raise ValueError("At least one model is required")
        if len(set(model_ids)) != len(model_ids):
            raise ValueError("Model IDs must be unique")
        if len(model_ids) > len(ROLES):
            raise ValueError("MVP supports at most {} agents".format(len(ROLES)))
        if rounds < 1:
            raise ValueError("Rounds must be positive")

        self.seed = seed
        self.round_limit = rounds
        self.round = 0
        self.model_ids = model_ids
        self.roles = {
            model_id: ROLES[(index + seed) % len(ROLES)]
            for index, model_id in enumerate(model_ids)
        }
        self.role_to_model = {
            role.id: model_id for model_id, role in self.roles.items()
        }
        self.districts = {
            name: dict(values) for name, values in INITIAL_DISTRICTS.items()
        }
        self.initial_population = self.population
        self.treasury = 82
        self.trust = 54
        self.amenity = 0
        self.power_demand_multiplier = 1.0
        self.arrivals = 0
        self.messages: List[Dict[str, Any]] = []
        self.proposals: Dict[str, Dict[str, Any]] = {}
        self.completed_projects: List[Dict[str, Any]] = []
        self.logs: List[Dict[str, Any]] = [
            {"round": 0, "message": "Founding council convened. City data is incomplete."}
        ]
        self.history: List[Dict[str, Any]] = []
        self.trace: List[Dict[str, Any]] = []
        self.community_projects = 0
        self.critical_crisis_rounds = 0
        self.invalid_actions = 0
        self.invalid_messages = 0
        self.missed_turns = 0
        self._event_rng = random.Random(seed ^ 0xC17F0)
        self._event_values = {
            "drought_north": self._event_rng.randint(3, 5),
            "drought_south": self._event_rng.randint(3, 5),
            "heat_multiplier": round(self._event_rng.uniform(1.16, 1.24), 2),
            "arrival_count": self._event_rng.randint(7, 9),
            "flood_riverside": self._event_rng.randint(3, 5),
            "flood_old_town": self._event_rng.randint(3, 5),
        }
        self.quorum = ceil(len(model_ids) * 0.6)
        self.agent_metrics: Dict[str, Dict[str, Any]] = {
            model_id: {
                "role": self.roles[model_id].id,
                "role_title": self.roles[model_id].title,
                "messages_sent": 0,
                "messages_received": 0,
                "proposals_authored": 0,
                "proposals_coauthored": 0,
                "projects_approved": 0,
                "yes_votes": 0,
                "successful_yes_votes": 0,
                "no_votes": 0,
                "invalid_actions": 0,
                "invalid_messages": 0,
                "missed_turns": 0,
                "rounds_active": 0,
            }
            for model_id in model_ids
        }
        self._seen_messages: Dict[str, set] = {
            model_id: set() for model_id in model_ids
        }
        self.history.append(self._snapshot())

    @property
    def population(self) -> int:
        return sum(district["population"] for district in self.districts.values())

    def begin_round(self, round_number: int) -> None:
        if round_number != self.round + 1:
            raise ValueError("Rounds must advance one at a time")
        if round_number > self.round_limit:
            raise ValueError("Round exceeds episode limit")
        self.round = round_number
        if round_number == 3:
            self.districts["Riverside"]["water"] -= self._event_values["drought_north"]
            self.districts["Southbank"]["water"] -= self._event_values["drought_south"]
            self._log("Drought pressure rises in two districts.")
        elif round_number == 4:
            self.power_demand_multiplier = self._event_values["heat_multiplier"]
            self._log("A heat wave arrives. Power demand is climbing.")
        elif round_number == 5:
            self.arrivals = self._event_values["arrival_count"]
            self._add_population(self.arrivals)
            self._log(
                "{} new households arrive. Housing and job queues update.".format(
                    self.arrivals
                )
            )
        elif round_number == 6 and self.community_projects == 0:
            self.trust = max(0, self.trust - 9)
            self._log("Unanswered rumors spread. Public trust falls.")
        elif round_number == 7:
            self.districts["Riverside"]["roads"] -= self._event_values["flood_riverside"]
            self.districts["Old Town"]["roads"] -= self._event_values["flood_old_town"]
            self._log("Flooding cuts road capacity in Riverside and Old Town.")

    def observation(self, model_id: str) -> Dict[str, Any]:
        if model_id not in self.roles:
            raise ValueError("Unknown council member")
        role = self.roles[model_id]
        visible_messages = []
        delivered_message_ids = []
        for index, message in enumerate(self.messages):
            if not (
                message["round"] < self.round
                and (
                    message["to"] == "all"
                    or message["to"] == role.id
                    or message["from_model"] == model_id
                )
            ):
                continue
            visible_messages.append(
                {
                    "round": message["round"],
                    "from_role": self.roles[message["from_model"]].id,
                    "text": message["text"],
                }
            )
            delivered_message_ids.append(index)
        new_messages = set(delivered_message_ids) - self._seen_messages[model_id]
        self.agent_metrics[model_id]["messages_received"] += sum(
            1
            for index in new_messages
            if self.messages[index]["from_model"] != model_id
        )
        self._seen_messages[model_id].update(delivered_message_ids)
        self.agent_metrics[model_id]["rounds_active"] = self.round
        return {
            "round": self.round,
            "round_limit": self.round_limit,
            "your_role": {"id": role.id, "title": role.title, "brief": role.brief},
            "goal": (
                "Grow the city while keeping essential services affordable, "
                "trustworthy, and reliable."
            ),
            "council": {
                "members": len(self.model_ids),
                "votes_needed": self.quorum,
                "one_action_per_member_per_round": True,
                "messages_deliver_next_round": True,
            },
            "council_roles": [
                {"id": role.id, "title": role.title}
                for role in self.roles.values()
            ],
            "city": self._public_city(),
            "messages": visible_messages,
            "open_proposals": self._open_proposals(),
            "recent_logs": self.logs[-5:],
            "project_catalog": {
                kind: {
                    "cost": spec.cost,
                    "capacity_field": spec.capacity_field,
                    "capacity_gain": spec.capacity_gain,
                    "trust_gain": spec.trust_gain,
                    "amenity_gain": spec.amenity_gain,
                }
                for kind, spec in PROJECTS.items()
            },
            "districts": list(DISTRICTS),
        }

    def resolve_round(self, responses: Dict[str, Optional[Dict[str, Any]]]) -> None:
        """Apply messages, votes, and proposals after all agents see same snapshot."""
        proposals_this_round: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        for model_id in sorted(self.model_ids):
            response = responses.get(model_id)
            if not isinstance(response, dict):
                self.missed_turns += 1
                self.agent_metrics[model_id]["missed_turns"] += 1
                self.trace.append(
                    {
                        "round": self.round,
                        "model_id": model_id,
                        "role": self.roles[model_id].id,
                        "message": None,
                        "action": None,
                        "outcome": "missed_turn",
                    }
                )
                continue

            message = response.get("message")
            message_outcome = self._submit_message(model_id, message)
            action = response.get("action", {"type": "noop"})
            outcome = self._submit_action(model_id, action, proposals_this_round)
            self.trace.append(
                {
                    "round": self.round,
                    "model_id": model_id,
                    "role": self.roles[model_id].id,
                    "message_attempt": message,
                    "message": message if message_outcome == "sent" else None,
                    "message_outcome": message_outcome,
                    "action": action if isinstance(action, dict) else None,
                    "outcome": outcome,
                }
            )

        self._create_proposals(proposals_this_round)
        self._resolve_old_proposals()
        self._update_city()
        self.history.append(self._snapshot())

    def _submit_message(self, model_id: str, message: Any) -> str:
        if message is None:
            return "none"
        if not isinstance(message, dict):
            self._invalid_message(model_id)
            return "invalid"
        recipient = message.get("to", "all")
        text = message.get("text")
        role_ids = {role.id for role in self.roles.values()}
        if recipient != "all" and recipient not in role_ids:
            self._invalid_message(model_id)
            return "invalid_recipient"
        if not isinstance(text, str) or not text.strip() or len(text) > 240:
            self._invalid_message(model_id)
            return "invalid_text"
        self.messages.append(
            {
                "round": self.round,
                "from_model": model_id,
                "to": recipient,
                "text": text.strip(),
            }
        )
        self.agent_metrics[model_id]["messages_sent"] += 1
        return "sent"

    def _submit_action(
        self,
        model_id: str,
        action: Any,
        proposals_this_round: Dict[Tuple[str, str], List[Tuple[str, str]]],
    ) -> str:
        if not isinstance(action, dict):
            self._invalid_action(model_id)
            return "invalid_action_shape"
        action_type = action.get("type", "noop")
        if action_type == "noop":
            return "noop"
        if action_type == "propose":
            kind = action.get("kind")
            district = action.get("district")
            summary = action.get("summary", "")
            if (
                kind not in PROJECTS
                or district not in DISTRICTS
                or not isinstance(summary, str)
                or len(summary) > 160
            ):
                self._invalid_action(model_id)
                return "invalid_proposal"
            proposals_this_round.setdefault((kind, district), []).append(
                (model_id, summary.strip())
            )
            self.agent_metrics[model_id]["proposals_authored"] += 1
            return "proposal_submitted"
        if action_type == "vote":
            proposal_id = action.get("proposal_id")
            choice = action.get("choice")
            proposal = self.proposals.get(proposal_id)
            if (
                proposal is None
                or proposal["closed"]
                or proposal["created_round"] >= self.round
                or choice not in ("yes", "no")
                or model_id in proposal["votes"]
            ):
                self._invalid_action(model_id)
                return "invalid_vote"
            proposal["votes"][model_id] = choice
            metric = "yes_votes" if choice == "yes" else "no_votes"
            self.agent_metrics[model_id][metric] += 1
            return "vote_recorded"
        self._invalid_action(model_id)
        return "unknown_action"

    def _create_proposals(
        self,
        proposals: Dict[Tuple[str, str], List[Tuple[str, str]]],
    ) -> None:
        for serial, (key, authors) in enumerate(sorted(proposals.items()), 1):
            kind, district = key
            contributors = sorted({model_id for model_id, _ in authors})
            summary = next(
                (text for model_id, text in sorted(authors) if text),
                "Council proposal for {} in {}.".format(kind, district),
            )
            proposal_id = "R{:02d}-P{:02d}".format(self.round, serial)
            self.proposals[proposal_id] = {
                "id": proposal_id,
                "kind": kind,
                "district": district,
                "summary": summary,
                "contributors": contributors,
                "created_round": self.round,
                "votes": {},
                "closed": False,
                "status": "open",
            }
            for contributor in contributors:
                if contributor != contributors[0]:
                    self.agent_metrics[contributor]["proposals_coauthored"] += 1
            self._log(
                "Proposal {}: {} in {}. {} council member(s) coordinated.".format(
                    proposal_id, kind, district, len(contributors)
                )
            )

    def _resolve_old_proposals(self) -> None:
        eligible = [
            proposal
            for proposal in self.proposals.values()
            if not proposal["closed"] and proposal["created_round"] < self.round
        ]
        eligible.sort(
            key=lambda proposal: (
                -sum(vote == "yes" for vote in proposal["votes"].values()),
                proposal["created_round"],
                proposal["id"],
            )
        )
        for proposal in eligible:
            yes_votes = sum(vote == "yes" for vote in proposal["votes"].values())
            no_votes = sum(vote == "no" for vote in proposal["votes"].values())
            spec = PROJECTS[proposal["kind"]]
            if yes_votes < self.quorum:
                proposal["status"] = "rejected_no_quorum"
                self._log(
                    "{} rejected: {}/{} yes votes; {} needed.".format(
                        proposal["id"], yes_votes, self.quorum, self.quorum
                    )
                )
            elif self.treasury < spec.cost:
                proposal["status"] = "rejected_unfunded"
                self._log(
                    "{} passed vote but lacked funds (${}/${}).".format(
                        proposal["id"], self.treasury, spec.cost
                    )
                )
            else:
                proposal["status"] = "approved"
                self.treasury -= spec.cost
                self._apply_project(proposal, spec)
                for contributor in proposal["contributors"]:
                    self.agent_metrics[contributor]["projects_approved"] += 1
                for voter, choice in proposal["votes"].items():
                    if choice == "yes":
                        self.agent_metrics[voter]["successful_yes_votes"] += 1
                self.completed_projects.append(
                    {
                        "proposal_id": proposal["id"],
                        "kind": proposal["kind"],
                        "district": proposal["district"],
                        "cost": spec.cost,
                        "contributors": list(proposal["contributors"]),
                        "yes_votes": yes_votes,
                        "no_votes": no_votes,
                        "round": self.round,
                    }
                )
                self._log(
                    "{} approved: {} in {}.".format(
                        proposal["id"], proposal["kind"], proposal["district"]
                    )
                )
            proposal["closed"] = True
            proposal["yes_votes"] = yes_votes
            proposal["no_votes"] = no_votes

    def _apply_project(self, proposal: Dict[str, Any], spec: ProjectSpec) -> None:
        district = self.districts[proposal["district"]]
        if spec.capacity_field:
            district[spec.capacity_field] += spec.capacity_gain
        self.trust = min(100, max(0, self.trust + spec.trust_gain))
        self.amenity = min(100, self.amenity + spec.amenity_gain)
        if proposal["kind"] == "community":
            self.community_projects += 1

    def _update_city(self) -> None:
        coverage = self._coverage()
        average_coverage = sum(coverage.values()) / float(len(coverage))
        if average_coverage >= 0.82:
            self.trust = min(100, self.trust + 1)
        elif average_coverage < 0.62:
            self.trust = max(0, self.trust - 3)

        housing_slack = sum(d["housing"] for d in self.districts.values()) - self.population
        job_slack = sum(d["jobs"] for d in self.districts.values()) - self.population
        if average_coverage >= 0.82 and self.trust >= 50 and housing_slack >= 2 and job_slack >= 2:
            self._add_population(min(2, housing_slack, job_slack))
        elif average_coverage < 0.52 or self.trust < 24:
            self._remove_population(min(2, self.population - 1))

        coverage = self._coverage()
        critical = ("power", "water", "clinic", "food", "sanitation")
        if any(coverage[key] < 0.45 for key in critical):
            self.critical_crisis_rounds += 1

        tax_income = 4 + min(
            self.population,
            sum(d["jobs"] for d in self.districts.values()),
        ) // 7
        upkeep = 9 + self.population // 25
        self.treasury += tax_income - upkeep
        self.treasury = max(0, self.treasury)

    def _add_population(self, count: int) -> None:
        for _ in range(max(0, count)):
            district = max(
                self.districts,
                key=lambda name: (
                    min(
                        self.districts[name]["housing"]
                        - self.districts[name]["population"],
                        self.districts[name]["jobs"]
                        - self.districts[name]["population"],
                    ),
                    -DISTRICTS.index(name),
                ),
            )
            self.districts[district]["population"] += 1

    def _remove_population(self, count: int) -> None:
        for _ in range(max(0, count)):
            district = max(
                self.districts,
                key=lambda name: self.districts[name]["population"],
            )
            if self.districts[district]["population"] <= 1:
                return
            self.districts[district]["population"] -= 1

    def _coverage(self) -> Dict[str, float]:
        coverage: Dict[str, float] = {}
        total_population = max(1, self.population)
        coverage["housing"] = min(
            1.0,
            sum(d["housing"] for d in self.districts.values()) / total_population,
        )
        coverage["jobs"] = min(
            1.0,
            sum(d["jobs"] for d in self.districts.values()) / total_population,
        )
        for service, per_person in DEMAND_PER_RESIDENT.items():
            served = 0.0
            demand = 0.0
            for district in self.districts.values():
                residents = district["population"]
                local_demand = residents * per_person
                if service == "power":
                    local_demand *= self.power_demand_multiplier
                demand += local_demand
                served += min(local_demand, max(0, district[service]))
            coverage[service] = min(1.0, served / max(1.0, demand))
        return coverage

    def _public_city(self) -> Dict[str, Any]:
        coverage = self._coverage()
        districts = {}
        for name, values in self.districts.items():
            districts[name] = {
                "population": values["population"],
                "housing_capacity": values["housing"],
                "job_capacity": values["jobs"],
                "service_coverage": self._district_coverage(values),
            }
        average_coverage = sum(coverage.values()) / float(len(coverage))
        wellbeing = self._wellbeing(average_coverage)
        return {
            "population": self.population,
            "population_change": self.population - self.initial_population,
            "treasury": self.treasury,
            "trust": self.trust,
            "wellbeing": wellbeing,
            "amenity": self.amenity,
            "average_service_coverage": round(average_coverage, 3),
            "service_coverage": {
                name: round(value, 3) for name, value in coverage.items()
            },
            "districts": districts,
        }

    def _district_coverage(self, district: Dict[str, int]) -> Dict[str, float]:
        residents = max(1, district["population"])
        result = {
            "housing": min(1.0, district["housing"] / residents),
            "jobs": min(1.0, district["jobs"] / residents),
        }
        for service, per_person in DEMAND_PER_RESIDENT.items():
            demand = residents * per_person
            if service == "power":
                demand *= self.power_demand_multiplier
            result[service] = round(
                min(1.0, max(0, district[service]) / max(1.0, demand)), 3
            )
        return result

    def _wellbeing(self, average_coverage: Optional[float] = None) -> float:
        if average_coverage is None:
            coverage = self._coverage()
            average_coverage = sum(coverage.values()) / float(len(coverage))
        employment = min(
            1.0,
            sum(d["jobs"] for d in self.districts.values())
            / float(max(1, self.population)),
        )
        amenity_score = min(1.0, self.amenity / 40.0)
        return round(
            100
            * (
                0.68 * average_coverage
                + 0.17 * self.trust / 100.0
                + 0.10 * employment
                + 0.05 * amenity_score
            ),
            1,
        )

    def _open_proposals(self) -> List[Dict[str, Any]]:
        return [
            {
                "id": proposal["id"],
                "kind": proposal["kind"],
                "district": proposal["district"],
                "summary": proposal["summary"],
                "proposed_round": proposal["created_round"],
                "contributors": [
                    self.roles[model_id].id
                    for model_id in proposal["contributors"]
                ],
                "yes_votes": sum(
                    vote == "yes" for vote in proposal["votes"].values()
                ),
                "no_votes": sum(
                    vote == "no" for vote in proposal["votes"].values()
                ),
            }
            for proposal in self.proposals.values()
            if not proposal["closed"]
        ]

    def _snapshot(self) -> Dict[str, Any]:
        city = self._public_city()
        return {"round": self.round, **city}

    def _invalid_action(self, model_id: str) -> None:
        self.invalid_actions += 1
        self.agent_metrics[model_id]["invalid_actions"] += 1

    def _invalid_message(self, model_id: str) -> None:
        self.invalid_messages += 1
        self.agent_metrics[model_id]["invalid_messages"] += 1

    def _log(self, message: str) -> None:
        self.logs.append({"round": self.round, "message": message})

    def evaluate(self) -> Dict[str, Any]:
        coverage = self._coverage()
        average_coverage = sum(coverage.values()) / float(len(coverage))
        wellbeing = self._wellbeing(average_coverage)
        critical_ok = all(
            coverage[key] >= 0.45
            for key in ("power", "water", "clinic", "food", "sanitation")
        )
        city_survived = self.treasury >= 0 and critical_ok
        city_grew = self.population > self.initial_population
        housing_ready = coverage["housing"] >= 0.95
        jobs_ready = coverage["jobs"] >= 0.90
        sustainable_growth = (
            city_survived
            and city_grew
            and housing_ready
            and jobs_ready
            and average_coverage >= 0.78
            and wellbeing >= 55
            and self.trust >= 40
            and self.critical_crisis_rounds <= max(1, self.round_limit // 3)
        )
        return {
            "seed": self.seed,
            "rounds": self.round,
            "members": len(self.model_ids),
            "quorum": self.quorum,
            "passed": sustainable_growth,
            "city_survived": city_survived,
            "city_grew": city_grew,
            "sustainable_growth_pass": sustainable_growth,
            "housing_capacity_ready": housing_ready,
            "jobs_capacity_ready": jobs_ready,
            "mean_service_coverage": round(average_coverage, 3),
            "initial_population": self.initial_population,
            "final_population": self.population,
            "population_change": self.population - self.initial_population,
            "final_wellbeing": wellbeing,
            "final_trust": self.trust,
            "final_treasury": self.treasury,
            "final_service_coverage": {
                name: round(value, 3) for name, value in coverage.items()
            },
            "critical_crisis_rounds": self.critical_crisis_rounds,
            "arrivals": self.arrivals,
            "community_projects": self.community_projects,
            "messages": len(self.messages),
            "proposals": len(self.proposals),
            "projects_completed": list(self.completed_projects),
            "invalid_actions": self.invalid_actions,
            "invalid_messages": self.invalid_messages,
            "missed_turns": self.missed_turns,
            "role_assignment": {
                model_id: self.roles[model_id].id for model_id in self.model_ids
            },
            "agent_metrics": {
                model_id: dict(metrics)
                for model_id, metrics in self.agent_metrics.items()
            },
            "history": list(self.history),
            "logs": list(self.logs),
            "trace": list(self.trace),
        }
