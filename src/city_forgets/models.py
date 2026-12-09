"""Pinned OpenCode Go pricing snapshot for the low-cost evaluation track."""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    input_per_million: float
    output_per_million: float
    cache_read_per_million: Optional[float]
    go_monthly_allowance: Optional[int]
    go_plus_monthly_allowance: Optional[int]
    teams_monthly_allowance: Optional[int]
    promotional: bool = False
    training: bool = False
    note: str = ""
    cache_write_per_million: Optional[float] = None

    def estimate_cost(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float:
        """Estimate list-price equivalent; input excludes cache read/write tokens."""
        cache_read_tokens = max(0, cache_read_tokens)
        cache_write_tokens = max(0, cache_write_tokens)
        cache_rate = (
            self.cache_read_per_million
            if self.cache_read_per_million is not None
            else self.input_per_million
        )
        cache_write_rate = (
            self.cache_write_per_million
            if self.cache_write_per_million is not None
            else 0.0
        )
        return (
            input_tokens * self.input_per_million
            + cache_read_tokens * cache_rate
            + cache_write_tokens * cache_write_rate
            + output_tokens * self.output_per_million
        ) / 1_000_000


LOW_COST_MODELS: Tuple[ModelSpec, ...] = (
    ModelSpec(
        "hy4-flash", "Hy4 Flash", 0.07, 0.281, 0.003, 100, 200, 105
    ),
    ModelSpec(
        "muse-spark-1.2-contributor",
        "Muse Spark 1.2 Contributor",
        0.10,
        0.20,
        0.002,
        60,
        120,
        65,
        training=True,
        note="Contributor model; training enabled, ZDR disabled, region-limited.",
    ),
    ModelSpec(
        "muse-spark-1.3-contributor",
        "Muse Spark 1.3 Contributor",
        0.10,
        0.20,
        0.002,
        60,
        120,
        65,
        training=True,
        note="Contributor model; training enabled, ZDR disabled, region-limited.",
    ),
    ModelSpec(
        "gpt-6-luna",
        "GPT-6 Luna",
        0.10,
        0.50,
        0.01,
        15,
        60,
        20,
        note="List estimate uses 12-hour cache-write tier; stats omit cache TTL.",
        cache_write_per_million=0.25,
    ),
    ModelSpec(
        "claude-haiku-5-5",
        "Claude Haiku 5.5",
        0.10,
        0.50,
        0.01,
        15,
        60,
        20,
        cache_write_per_million=0.125,
    ),
    ModelSpec(
        "mimo-v2.6-flash", "MiMo-V2.6-Flash", 0.14, 0.28, 0.0028, 60, 120, 65
    ),
    ModelSpec(
        "glm-5.3-flash", "GLM-5.3-Flash", 0.15, 0.50, 0.03, 60, 180, 65
    ),
    ModelSpec(
        "qwen3.8-flash",
        "Qwen3.8 Flash",
        0.15,
        0.47,
        0.016,
        30,
        90,
        35,
        cache_write_per_million=0.20,
    ),
    ModelSpec(
        "deepseek-v4.1-flash",
        "DeepSeek V4.1 Flash 1017",
        0.15,
        0.60,
        0.003,
        100,
        200,
        105,
        note="Weekday UTC time-window multiplier may apply.",
    ),
    ModelSpec(
        "minimax-m3.1-flash",
        "MiniMax M3.1 Flash",
        0.15,
        0.60,
        0.015,
        20,
        80,
        25,
    ),
)

PROMOTIONAL_MODELS: Tuple[ModelSpec, ...] = (
    ModelSpec(
        "beam-contributor",
        "Beam Contributor",
        0.0,
        0.0,
        0.0,
        None,
        None,
        None,
        promotional=True,
        training=True,
        note="Promotional free access; training enabled; availability can change.",
    ),
    ModelSpec(
        "iceman-contributor-free",
        "Iceman Contributor Free",
        0.0,
        0.0,
        0.0,
        None,
        None,
        None,
        promotional=True,
        training=True,
        note="Limited-time free access; training enabled; availability can change.",
    ),
    ModelSpec(
        "subq-savant-1.4-free",
        "SubQ Savant 1.4 Free",
        0.0,
        0.0,
        0.0,
        None,
        None,
        None,
        promotional=True,
        note="Beta promotional access; availability can change.",
    ),
)

ALL_MODELS: Dict[str, ModelSpec] = {
    model.id: model for model in LOW_COST_MODELS + PROMOTIONAL_MODELS
}


def resolve_models(
    model_ids: Tuple[str, ...] = (),
    include_promotional: bool = False,
) -> Tuple[ModelSpec, ...]:
    if model_ids:
        if len(set(model_ids)) != len(model_ids):
            raise ValueError("Model IDs must be unique")
        unknown = sorted(set(model_ids) - set(ALL_MODELS))
        if unknown:
            raise ValueError("Unknown Go model ID(s): {}".format(", ".join(unknown)))
        selected = tuple(ALL_MODELS[model_id] for model_id in model_ids)
    else:
        selected = LOW_COST_MODELS
    if include_promotional:
        existing = {model.id for model in selected}
        selected += tuple(
            model for model in PROMOTIONAL_MODELS if model.id not in existing
        )
    return selected
