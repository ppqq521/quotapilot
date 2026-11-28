"""Phase A advisory router — a pure function that chooses agents, never executes.

Score (as specified in the roadmap)::

    score = w_fit·fit + w_burn·urgency − w_cost·RealCost·shadow_penalty
            + w_speed·speed − penalties

RealCost::

    RealCost = [I·(1−h)·W + I·h·R + O·P] / 1e6

- ``I`` input tokens, ``O`` output tokens
- ``W`` cache-write price, ``R`` cache-read price, ``P`` output price (USD / 1M tokens)
- ``h`` cache hit ratio, clamped to ``[0.90, 0.98]``
- contexts above 200K / 272K tokens pay a 1.5× / 2.0× cliff multiplier

Constraints enforced here:
- total / per-task cash cost cap
- per-wave concurrency cap
- protected quota pools (e.g. a weekly pool below its floor)
- high-risk hard gate (capable model + human approval, safe modes only)
- security reviews must use a different provider from the implementation
- research must never run on Google Gemini/Antigravity/Flow compute

The function is deterministic and does no I/O, which keeps it unit-testable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from .agent_registry import Capability, CapabilityMatrix, Price
from .taskgraph import TaskGraph, TaskNode, topological_order, waves as graph_waves

CACHE_HIT_MIN = 0.90
CACHE_HIT_MAX = 0.98
CONTEXT_CLIFFS: tuple[tuple[int, float], ...] = ((272_000, 2.0), (200_000, 1.5))

DEFAULT_WEIGHTS: dict[str, float] = {"fit": 0.6, "burn": 0.25, "cost": 0.2, "speed": 0.1}
DEFAULT_PROTECT_POOLS: frozenset[str] = frozenset({"agy_gemini_weekly", "agy_claude_5h"})
DEFAULT_SHADOW_FACTORS: dict[str, float] = {
    "agy_gemini_weekly": 0.25,
    "agy_claude_5h": 0.25,
    "paid_gemini_api": 1.0,
    "external": 1.0,
    "local": 0.0,
}
DEFAULT_CASH_FACTORS: dict[str, float] = {
    "agy_gemini_weekly": 0.0,
    "agy_claude_5h": 0.0,
    "paid_gemini_api": 1.0,
    "external": 1.0,
    "local": 0.0,
}
FORBIDDEN_MODES: frozenset[str] = frozenset({"bypassPermissions", "full-access", "bypass", "dangerous"})
READ_ONLY_TYPES: frozenset[str] = frozenset({"spec", "review", "security_review", "analysis", "research"})
WRITABLE_IMPLEMENT_TYPES: frozenset[str] = frozenset({"implement", "refactor", "bugfix", "infra", "data"})
# A human override may relax soft preferences, but never these project hard rules.
NON_OVERRIDABLE_VIOLATIONS: frozenset[str] = frozenset({"research_forbidden_on_google_pool", "high_risk_incapable"})


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def context_cliff_multiplier(tokens: int | float | None) -> float:
    """Return the long-context price multiplier (>200K 1.5×, >272K 2.0×)."""
    try:
        value = int(tokens or 0)
    except (TypeError, ValueError):
        return 1.0
    for threshold, multiplier in CONTEXT_CLIFFS:
        if value > threshold:
            return multiplier
    return 1.0


def real_cost_detail(
    input_tokens: int,
    output_tokens: int,
    write_per_mtok: float,
    read_per_mtok: float,
    output_per_mtok: float,
    *,
    cache_hit: float = 0.95,
    context_tokens: int | None = None,
) -> dict[str, Any]:
    """Return the RealCost breakdown used both for scoring and rationale."""
    h_raw = float(cache_hit)
    h = clamp(h_raw, CACHE_HIT_MIN, CACHE_HIT_MAX)
    cliff = context_cliff_multiplier(context_tokens if context_tokens is not None else input_tokens)
    write_cost = float(input_tokens) * (1.0 - h) * float(write_per_mtok) * cliff
    read_cost = float(input_tokens) * h * float(read_per_mtok) * cliff
    output_cost = float(output_tokens) * float(output_per_mtok) * cliff
    total = (write_cost + read_cost + output_cost) / 1_000_000.0
    return {
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "cache_hit": round(h, 6),
        "cache_hit_clamped": abs(h - h_raw) > 1e-12,
        "context_tokens": int(context_tokens if context_tokens is not None else input_tokens),
        "cliff_multiplier": cliff,
        "write_cost_usd": write_cost / 1_000_000.0,
        "read_cost_usd": read_cost / 1_000_000.0,
        "output_cost_usd": output_cost / 1_000_000.0,
        "total_usd": total,
    }


def real_cost(
    input_tokens: int,
    output_tokens: int,
    write_per_mtok: float,
    read_per_mtok: float,
    output_per_mtok: float,
    *,
    cache_hit: float = 0.95,
    context_tokens: int | None = None,
) -> float:
    """Compute ``[I(1−h)W + I·h·R + O·P]/1e6`` with cache/cliff rules applied."""
    return real_cost_detail(
        input_tokens,
        output_tokens,
        write_per_mtok,
        read_per_mtok,
        output_per_mtok,
        cache_hit=cache_hit,
        context_tokens=context_tokens,
    )["total_usd"]


def real_cost_for(capability: Capability, node: TaskNode, *, cache_hit: float = 0.95) -> dict[str, Any]:
    price = capability.prices
    return real_cost_detail(
        node.input_tokens,
        node.output_tokens,
        price.write_per_mtok,
        price.read_per_mtok,
        price.output_per_mtok,
        cache_hit=cache_hit,
        context_tokens=node.context_tokens,
    )


def parse_router_weights(raw: str | dict[str, Any] | None) -> dict[str, float]:
    """Parse ``fit=0.6,burn=0.25,cost=0.2,speed=0.1`` (or JSON)."""
    weights = dict(DEFAULT_WEIGHTS)
    if not raw:
        return weights
    data: dict[str, Any]
    if isinstance(raw, dict):
        data = dict(raw)
    else:
        text = str(raw).strip()
        if text.startswith("{"):
            import json

            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}
            for part in text.split(","):
                if "=" in part:
                    key, value = part.split("=", 1)
                    data[key.strip()] = value.strip()
    for key, value in data.items():
        clean = key.strip().lower().removeprefix("w_").removesuffix("_weight")
        if clean not in weights:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            weights[clean] = number
    return weights


def parse_cost_caps(raw: str | dict[str, Any] | None) -> dict[str, float | None]:
    """Parse ``per_task=0.5,total=3`` (or JSON) into USD caps."""
    caps: dict[str, float | None] = {"per_task_usd": None, "total_usd": None}
    if not raw:
        return caps
    data: dict[str, Any]
    if isinstance(raw, dict):
        data = dict(raw)
    else:
        text = str(raw).strip()
        if text.startswith("{"):
            import json

            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}
            for part in text.split(","):
                if "=" in part:
                    key, value = part.split("=", 1)
                    data[key.strip()] = value.strip()
    aliases = {
        "per_task": "per_task_usd",
        "per_task_usd": "per_task_usd",
        "task": "per_task_usd",
        "total": "total_usd",
        "total_usd": "total_usd",
        "plan": "total_usd",
    }
    for key, value in data.items():
        clean = aliases.get(key.strip().lower())
        if not clean:
            continue
        try:
            caps[clean] = max(0.0, float(value))
        except (TypeError, ValueError):
            continue
    return caps


@dataclass
class RouterConfig:
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    max_concurrency: int = 3
    cost_cap_usd: float | None = None
    per_task_cap_usd: float | None = None
    protect_pools: frozenset[str] = DEFAULT_PROTECT_POOLS
    protect_floor_pct: float = 20.0
    shadow_factors: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_SHADOW_FACTORS))
    cash_factors: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_CASH_FACTORS))
    cache_hit: float = 0.95
    allow_google_for_research: bool = False
    require_security_heterogeneity: bool = True
    cost_baseline_usd: float = 0.02
    risk_floor_fit: float = 0.72
    security_min_fit: float = 0.8
    feedback: dict[tuple[str, str, str], float] = field(default_factory=dict)
    model_overrides: dict[str, Any] = field(default_factory=dict)
    max_alternatives: int = 5


@dataclass
class PoolState:
    pool: str
    pct: float | None = None
    urgency: float = 0.0
    protected: bool = False
    expiring_usd: float | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "pool": self.pool,
            "pct": None if self.pct is None else round(self.pct, 2),
            "urgency": round(self.urgency, 4),
            "protected": self.protected,
            "expiring_usd": None if self.expiring_usd is None else round(self.expiring_usd, 2),
            "detail": self.detail,
        }


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def build_pool_states(
    pools: Iterable[dict[str, Any]] | None,
    *,
    protect_pools: Iterable[str] = DEFAULT_PROTECT_POOLS,
    floor_pct: float = 20.0,
) -> dict[str, PoolState]:
    """Convert telemetry pool cards into urgency/protection signals."""
    protect = set(protect_pools)
    states: dict[str, PoolState] = {}
    for card in pools or []:
        if not isinstance(card, dict):
            continue
        pool = str(card.get("pool") or "").strip()
        if not pool:
            continue
        meta = card.get("meta") if isinstance(card.get("meta"), dict) else {}
        pct = _as_float(card.get("pct"))
        if pct is None:
            pct = _as_float(meta.get("remaining_pct"))
        if pct is not None:
            pct = max(0.0, min(100.0, pct))
        remaining = None if pct is None else pct / 100.0
        urgency = 0.0
        detail = ""

        if pool in ("agy_gemini_weekly", "agy_claude_5h"):
            w5 = meta.get("window_5h") if isinstance(meta.get("window_5h"), dict) else {}
            wwk = meta.get("window_weekly") if isinstance(meta.get("window_weekly"), dict) else {}
            hours_left = _as_float(w5.get("hours_left") or meta.get("hours_left"))
            days_left = _as_float(wwk.get("days_left") or meta.get("days_left"))
            if pool == "agy_claude_5h":
                time_pressure = clamp(1.0 - (hours_left if hours_left is not None else 4.0) / 8.0, 0.0, 1.0)
            else:
                time_pressure = clamp(1.0 - (days_left if days_left is not None else 4.0) / 7.0, 0.0, 1.0)
            burn_pressure = (1.0 - remaining) if remaining is not None else 0.0
            urgency = clamp(0.65 * burn_pressure + 0.35 * time_pressure, 0.0, 1.0)
            detail = "5h rolling pool" if pool == "agy_claude_5h" else "weekly pool"
        elif pool == "flow_credits":
            credits = _as_float(meta.get("credits") or card.get("credits"))
            days_left = _as_float(meta.get("days_left") or card.get("days_left"))
            if credits and credits > 0:
                urgency = 0.85 if (days_left is not None and days_left <= 14) else 0.35
                detail = f"{credits:.0f} credits" + (f", {days_left:.0f}d left" if days_left is not None else "")
        elif pool == "paid_gemini_api":
            grant = meta.get("earliest_grant") if isinstance(meta.get("earliest_grant"), dict) else {}
            grant_days = _as_float(grant.get("days_left"))
            grant_remaining = _as_float(grant.get("remaining"))
            if grant_days is not None and grant_days <= 21 and (grant_remaining or 0) > 0:
                urgency = clamp(0.85 + 0.15 * (1.0 - grant_days / 21.0), 0.0, 1.0)
                detail = f"grant ${grant_remaining:.2f} expires in {grant_days:.0f}d"
            else:
                urgency = 0.1
                remaining_usd = _as_float(meta.get("remaining_usd"))
                detail = f"${remaining_usd:.2f} cash" if remaining_usd is not None else "cash pool"
        elif pool == "ai_studio_daily":
            urgency = clamp(0.4 * (1.0 - (remaining if remaining is not None else 0.5)) + 0.2, 0.0, 1.0)
            detail = "daily free tier"
        elif pool == "gdrive_bus":
            urgency = 0.1
            detail = "storage bus"

        protected = pool in protect and pct is not None and pct < floor_pct
        states[pool] = PoolState(
            pool=pool,
            pct=pct,
            urgency=round(urgency, 6),
            protected=protected,
            expiring_usd=_as_float((meta.get("earliest_grant") or {}).get("remaining"))
            if isinstance(meta.get("earliest_grant"), dict)
            else None,
            detail=detail,
        )
    return states


@dataclass
class Candidate:
    capability: Capability
    fit: float
    real_cost_usd: float
    shadow_cost_usd: float
    cash_cost_usd: float
    urgency: float
    score: float
    shadow_factor: float = 1.0
    penalties: dict[str, float] = field(default_factory=dict)
    hard_violations: list[str] = field(default_factory=list)
    protected: bool = False
    pool_state: PoolState | None = None

    @property
    def feasible(self) -> bool:
        return not self.hard_violations

    def to_alt(self) -> dict[str, Any]:
        return {
            "provider": self.capability.provider,
            "model": self.capability.model,
            "harness": self.capability.harness,
            "host_id": self.capability.host_id,
            "label": self.capability.label,
            "pool": self.capability.pool,
            "profile": self.capability.profile,
            "fit": round(self.fit, 4),
            "score": round(self.score, 4),
            "real_cost_usd": round(self.real_cost_usd, 8),
            "cash_cost_usd": round(self.cash_cost_usd, 8),
        }


def _pool_factor(mapping: dict[str, float], pool: str, default: float) -> float:
    if pool in mapping:
        return mapping[pool]
    if pool.startswith("agy_"):
        return mapping.get("agy_gemini_weekly", default)
    return default


def _mode_for(cap: Capability, node: TaskNode) -> str:
    high = node.risk == "high" or node.type == "security_review"
    read_only = node.type in READ_ONLY_TYPES
    if cap.provider == "claude":
        if high:
            return "default"
        return "plan" if read_only else "acceptEdits"
    if cap.provider == "codex":
        return "auto-review" if high else "auto"
    if cap.provider == "antigravity":
        if high:
            return "default"
        return "plan" if read_only else "accept-edits"
    return "default"


def _thinking_for(cap: Capability, node: TaskNode) -> str:
    if node.difficulty >= 4 and cap.reasoning >= 0.85:
        return "high"
    if node.difficulty <= 2 and cap.speed >= 0.9:
        return "low"
    return "medium"


def _override_target(raw: Any) -> tuple[str, str] | None:
    if not raw:
        return None
    if isinstance(raw, str) and "/" in raw:
        provider, model = raw.split("/", 1)
        return provider.strip(), model.strip()
    if isinstance(raw, dict):
        provider = str(raw.get("provider") or "").strip()
        model = str(raw.get("model") or raw.get("modelId") or "").strip()
        if provider and model:
            return provider, model
        combined = str(raw.get("provider_model") or "").strip()
        if "/" in combined:
            p, m = combined.split("/", 1)
            return p.strip(), m.strip()
    return None


def _build_candidate(
    cap: Capability,
    node: TaskNode,
    matrix: CapabilityMatrix,
    config: RouterConfig,
    states: dict[str, PoolState],
    harness_counts: dict[str, int],
) -> Candidate:
    fit = matrix.fit_for(cap, node.type, node.difficulty)
    cost_detail = real_cost_for(cap, node, cache_hit=config.cache_hit)
    real = float(cost_detail["total_usd"])
    shadow_factor = _pool_factor(config.shadow_factors, cap.pool, 1.0)
    cash_factor = _pool_factor(config.cash_factors, cap.pool, 1.0)
    shadow = real * shadow_factor
    cash = real * cash_factor
    state = states.get(cap.pool) or PoolState(pool=cap.pool)
    urgency = state.urgency

    cost_norm = min(2.0, real / max(config.cost_baseline_usd, 1e-9))
    weights = config.weights
    penalties: dict[str, float] = {}
    if state.protected:
        penalties["protected_pool"] = 0.75
    if node.risk == "high":
        if not cap.supports_high_risk:
            penalties["high_risk_incapable"] = 0.5
        elif fit < config.risk_floor_fit:
            penalties["high_risk_weak_fit"] = 0.4
    if node.context_tokens > 0.8 * cap.context_window:
        penalties["context_pressure"] = 0.15
    if harness_counts.get(cap.harness, 0) >= max(1, config.max_concurrency):
        penalties["concurrency"] = 0.5

    score = (
        weights["fit"] * fit
        + weights["burn"] * urgency
        - weights["cost"] * cost_norm * shadow_factor
        + weights["speed"] * cap.speed
        - sum(penalties.values())
    )

    hard: list[str] = []
    if "claude" in cap.model.lower() and cap.provider.lower() != "antigravity":
        hard.append("claude_requires_antigravity")
    if node.context_tokens > cap.context_window:
        hard.append(f"context {node.context_tokens} > window {cap.context_window}")
    if node.type == "research" and not config.allow_google_for_research and not cap.research_safe:
        hard.append("research_forbidden_on_google_pool")
    if node.risk == "high" and not cap.supports_high_risk:
        hard.append("high_risk_incapable")
    if node.must_use_pool and cap.pool != node.must_use_pool:
        hard.append(f"must_use_pool={node.must_use_pool}")

    return Candidate(
        capability=cap,
        fit=fit,
        real_cost_usd=real,
        shadow_cost_usd=shadow,
        cash_cost_usd=cash,
        urgency=urgency,
        score=score,
        shadow_factor=shadow_factor,
        penalties=penalties,
        hard_violations=hard,
        protected=state.protected,
        pool_state=state,
    )


def _why(
    cand: Candidate,
    node: TaskNode,
    runner_up: Candidate | None,
    *,
    is_en: bool,
    manual: bool = False,
    protected_avoided: bool = False,
) -> str:
    cap = cand.capability
    shadow = cand.shadow_factor
    if is_en:
        parts = [
            f"{cap.provider}/{cap.model} (harness={cap.harness}): fit {cand.fit:.2f}",
            f"pool urgency {cand.urgency:.2f}",
            f"RealCost ${cand.real_cost_usd:.4f} (shadow x{shadow:.2f})",
            f"speed {cap.speed:.2f} -> score {cand.score:.3f}",
        ]
        if runner_up:
            parts.append(f"runner-up {runner_up.capability.provider}/{runner_up.capability.model} is {cand.score - runner_up.score:.3f} lower")
        if protected_avoided:
            parts.append("avoided a protected quota pool")
        if node.type == "research":
            parts.append("research hard rule: never uses Google compute")
        if cap.profile:
            parts.append(f"profile '{cap.profile}' When-to-use notes matched")
        if manual:
            parts.append("manual override")
        return "; ".join(parts)
    parts = [
        f"{cap.provider}/{cap.model}（harness={cap.harness}）：能力 {cand.fit:.2f}",
        f"池紧迫度 {cand.urgency:.2f}",
        f"RealCost ${cand.real_cost_usd:.4f}（影子×{shadow:.2f}）",
        f"速度 {cap.speed:.2f} → 得分 {cand.score:.3f}",
    ]
    if runner_up:
        parts.append(f"次优 {runner_up.capability.provider}/{runner_up.capability.model} 低 {cand.score - runner_up.score:.3f}")
    if protected_avoided:
        parts.append("已避开受保护配额池")
    if node.type == "research":
        parts.append("调研硬约束：不使用 Google 算力池")
    if cap.profile:
        parts.append(f"profile「{cap.profile}」的 When-to-use notes 命中")
    if manual:
        parts.append("人工改派")
    return "；".join(parts)


def _sort_key(cand: Candidate) -> tuple[float, float, str, str]:
    return (-cand.score, cand.cash_cost_usd, cand.capability.provider, cand.capability.model)


def _cheapest_cash(candidates: Iterable[Candidate]) -> float:
    values = [c.cash_cost_usd for c in candidates if c.feasible]
    return min(values) if values else math.inf


def route_plan(
    graph: TaskGraph,
    matrix: CapabilityMatrix,
    *,
    pools: Iterable[dict[str, Any]] | None = None,
    config: RouterConfig | None = None,
) -> dict[str, Any]:
    """Pure scoring pass over a DAG.  Returns assignments, costs and rationale."""
    config = config or RouterConfig()
    if config.feedback:
        merged = dict(matrix.feedback)
        merged.update(config.feedback)
        matrix = CapabilityMatrix(matrix.capabilities, matrix.source, matrix.warnings, merged)

    states = build_pool_states(
        pools,
        protect_pools=config.protect_pools,
        floor_pct=config.protect_floor_pct,
    )
    order = topological_order(graph)
    wave_groups = graph_waves(graph)
    by_id = {n.id: n for n in graph.nodes}

    warnings: list[str] = []
    if not matrix.capabilities:
        return {
            "ok": False,
            "assignments": [],
            "unassigned": list(order),
            "est_cost": 0.0,
            "est_cost_shadow": 0.0,
            "est_cash_usd": 0.0,
            "budget": {"cap_usd": config.cost_cap_usd, "est_cost_usd": 0.0, "est_cash_usd": 0.0},
            "rationale": [],
            "warnings": ["能力矩阵为空：没有可路由的 provider/model。"],
            "waves": wave_groups,
            "by_pool": {},
            "human_approval_required": any(n.risk == "high" for n in graph.nodes),
            "executed": False,
            "mode": "suggest",
        }

    # Cheapest feasible cash cost per node, used to reserve budget for later nodes.
    min_cash: dict[str, float] = {}
    for node in graph.nodes:
        override = _override_target(config.model_overrides.get(node.id))
        if override:
            cap = matrix.find(override[0], override[1])
            if cap is not None:
                min_cash[node.id] = _build_candidate(cap, node, matrix, config, states, {}).cash_cost_usd
                continue
        cands = [_build_candidate(c, node, matrix, config, states, {}) for c in matrix.capabilities]
        min_cash[node.id] = _cheapest_cash(cands)

    assignments: list[dict[str, Any]] = []
    by_assign: dict[str, dict[str, Any]] = {}
    unassigned: list[str] = []
    spent_cash = 0.0
    spent_real = 0.0
    spent_shadow = 0.0
    over_budget = False
    implement_provider = ""

    for wave in wave_groups:
        harness_counts: dict[str, int] = {}
        for node_id in wave:
            node = by_id[node_id]
            override = _override_target(config.model_overrides.get(node_id))
            candidates = [
                _build_candidate(cap, node, matrix, config, states, harness_counts)
                for cap in matrix.capabilities
            ]
            feasible = [c for c in candidates if c.feasible]

            chosen: Candidate | None = None
            manual = False
            violations: list[str] = []
            protected_avoided = False

            # A human override is attempted first, even if automatic candidates
            # are all infeasible; the plan keeps it and reports violations.
            if override:
                cap = matrix.find(override[0], override[1])
                if cap is None:
                    warnings.append(f"{node.id}: 手工改派 {override[0]}/{override[1]} 不在能力矩阵中，回退自动路由。")
                else:
                    forced = _build_candidate(cap, node, matrix, config, states, harness_counts)
                    blocked = [v for v in forced.hard_violations if v in NON_OVERRIDABLE_VIOLATIONS]
                    if blocked:
                        # Project hard rules (e.g. research never on Google compute) cannot be overridden.
                        warnings.append(
                            f"{node.id}: 手工改派 {override[0]}/{override[1]} 违反不可覆盖的硬约束"
                            f"（{'; '.join(blocked)}），已回退自动路由。"
                        )
                    else:
                        chosen = forced
                        manual = True
                        violations = list(chosen.hard_violations)
                        if violations:
                            warnings.append(f"{node.id}: 手工改派违反硬约束但被保留：{'; '.join(violations)}")

            if chosen is None and not feasible:
                reasons: list[str] = []
                for cand in candidates:
                    for violation in cand.hard_violations:
                        if violation not in reasons:
                            reasons.append(violation)
                why = "无可用候选：" + ("; ".join(reasons) if reasons else "所有候选均违反硬约束")
                assignments.append(
                    {
                        "node_id": node.id,
                        "title": node.title,
                        "type": node.type,
                        "difficulty": node.difficulty,
                        "depends_on": list(node.depends_on),
                        "provider": "",
                        "model": "",
                        "harness": "",
                        "label": "",
                        "pool": "",
                        "profile": "",
                        "mode": "",
                        "thinking": "",
                        "feasible": False,
                        "score": 0.0,
                        "fit": 0.0,
                        "real_cost_usd": 0.0,
                        "shadow_cost_usd": 0.0,
                        "cash_cost_usd": 0.0,
                        "why_zh": why,
                        "why_en": "No feasible candidate for this node.",
                        "score_breakdown": {},
                        "alternatives": [c.to_alt() for c in sorted(candidates, key=_sort_key)[: config.max_alternatives]],
                        "manual_override": False,
                        "constraint_violations": [],
                        "acceptance": list(node.acceptance),
                        "allowed_files": list(node.allowed_files),
                    }
                )
                unassigned.append(node.id)
                continue

            if chosen is None:
                pool_pool = feasible
                unprotected = [c for c in pool_pool if not c.protected or node.must_use_pool == c.capability.pool]
                if unprotected:
                    if len(unprotected) < len(pool_pool):
                        protected_avoided = True
                    pool_pool = unprotected
                elif any(c.protected for c in pool_pool):
                    warnings.append(f"{node.id}: 全部候选都在受保护池内，无法避开。")

                if config.require_security_heterogeneity and node.type == "security_review":
                    if implement_provider:
                        cross = [c for c in pool_pool if c.capability.provider != implement_provider]
                        strong = [c for c in cross if c.fit >= config.security_min_fit]
                        if strong:
                            pool_pool = strong
                        elif cross:
                            pool_pool = cross
                            warnings.append(
                                f"{node.id}: 异构候选的安全评审能力均低于 {config.security_min_fit:g}，建议人工指定评审模型。"
                            )
                        else:
                            warnings.append(
                                f"{node.id}: 无异构 provider 可做安全评审（实现方 {implement_provider}），需人工指定。"
                            )

                if config.per_task_cap_usd is not None:
                    within = [c for c in pool_pool if c.cash_cost_usd <= config.per_task_cap_usd + 1e-12]
                    if within:
                        pool_pool = within
                    else:
                        warnings.append(f"{node.id}: 单节点现金成本超过上限 ${config.per_task_cap_usd:g}，无更低候选。")

                allowance = math.inf
                if config.cost_cap_usd is not None:
                    rest = [nid for nid in order if nid not in by_assign and nid != node.id]
                    reserve = sum(min_cash.get(nid, 0.0) for nid in rest if math.isfinite(min_cash.get(nid, math.inf)))
                    allowance = config.cost_cap_usd - spent_cash - reserve
                    within = [c for c in pool_pool if c.cash_cost_usd <= allowance + 1e-12]
                    if within:
                        pool_pool = within
                    else:
                        over_budget = True
                        warnings.append(
                            f"{node.id}: 剩余预算 ${max(0.0, allowance):.4f} 不足，选择最便宜可行候选，计划将超预算。"
                        )
                        pool_pool = sorted(pool_pool, key=lambda c: (c.cash_cost_usd, -c.score))

                chosen = min(pool_pool, key=_sort_key) if pool_pool else None
                if chosen is None:  # pragma: no cover - feasible was non-empty
                    unassigned.append(node.id)
                    continue

            ranked = sorted(feasible, key=_sort_key)
            runner_up = next(
                (
                    c
                    for c in ranked
                    if not (c.capability.provider == chosen.capability.provider and c.capability.model == chosen.capability.model)
                ),
                None,
            )
            if not manual and config.cost_cap_usd is not None and spent_cash + chosen.cash_cost_usd > config.cost_cap_usd + 1e-12:
                over_budget = True

            cap = chosen.capability
            mode = _mode_for(cap, node)
            if mode in FORBIDDEN_MODES:  # defensive: never plan an unattended mode
                mode = "default"
            breakdown = {
                "fit": config.weights["fit"] * chosen.fit,
                "urgency": config.weights["burn"] * chosen.urgency,
                "cost": -config.weights["cost"] * min(2.0, chosen.real_cost_usd / max(config.cost_baseline_usd, 1e-9))
                * _pool_factor(config.shadow_factors, cap.pool, 1.0),
                "speed": config.weights["speed"] * cap.speed,
                "penalties": -sum(chosen.penalties.values()),
            }
            if chosen.penalties:
                for key, value in chosen.penalties.items():
                    warnings.append(f"{node.id}: penalty {key}={value:g} ({cap.provider}/{cap.model})")
            if harness_counts.get(cap.harness, 0) >= max(1, config.max_concurrency):
                warnings.append(
                    f"{node.id}: wave 内 {cap.harness} 并发已达 {config.max_concurrency}，计划存在排队风险。"
                )

            entry: dict[str, Any] = {
                "node_id": node.id,
                "title": node.title,
                "type": node.type,
                "difficulty": node.difficulty,
                "depends_on": list(node.depends_on),
                "provider": cap.provider,
                "model": cap.model,
                "harness": cap.harness,
                "host_id": cap.host_id,
                "label": cap.label,
                "pool": cap.pool,
                "profile": cap.profile,
                "mode": mode,
                "thinking": _thinking_for(cap, node),
                "feasible": True,
                "score": round(chosen.score, 6),
                "fit": round(chosen.fit, 6),
                "real_cost_usd": round(chosen.real_cost_usd, 10),
                "shadow_cost_usd": round(chosen.shadow_cost_usd, 10),
                "cash_cost_usd": round(chosen.cash_cost_usd, 10),
                "urgency": round(chosen.urgency, 6),
                "context_cliff_multiplier": context_cliff_multiplier(node.context_tokens),
                "why_zh": _why(chosen, node, runner_up, is_en=False, manual=manual, protected_avoided=protected_avoided),
                "why_en": _why(chosen, node, runner_up, is_en=True, manual=manual, protected_avoided=protected_avoided),
                "score_breakdown": {k: round(v, 6) for k, v in breakdown.items()},
                "alternatives": [c.to_alt() for c in ranked if c is not chosen][: config.max_alternatives],
                "manual_override": manual,
                "constraint_violations": violations,
                "acceptance": list(node.acceptance),
                "allowed_files": list(node.allowed_files),
            }
            assignments.append(entry)
            by_assign[node.id] = entry
            spent_cash += chosen.cash_cost_usd
            spent_real += chosen.real_cost_usd
            spent_shadow += chosen.shadow_cost_usd
            harness_counts[cap.harness] = harness_counts.get(cap.harness, 0) + 1
            if node.type in WRITABLE_IMPLEMENT_TYPES:
                implement_provider = cap.provider

    if config.cost_cap_usd is not None and spent_cash > config.cost_cap_usd + 1e-9:
        over_budget = True

    # Pool-level roll-up.
    by_pool: dict[str, dict[str, Any]] = {}
    for entry in assignments:
        if not entry.get("feasible"):
            continue
        pool = str(entry["pool"])
        bucket = by_pool.setdefault(
            pool,
            {
                "pool": pool,
                "nodes": [],
                "real_cost_usd": 0.0,
                "shadow_cost_usd": 0.0,
                "cash_cost_usd": 0.0,
                "urgency": entry.get("urgency", 0.0),
                "protected": bool((states.get(pool) or PoolState(pool=pool)).protected),
            },
        )
        bucket["nodes"].append(entry["node_id"])
        bucket["real_cost_usd"] += float(entry["real_cost_usd"])
        bucket["shadow_cost_usd"] += float(entry["shadow_cost_usd"])
        bucket["cash_cost_usd"] += float(entry["cash_cost_usd"])
    for bucket in by_pool.values():
        for key in ("real_cost_usd", "shadow_cost_usd", "cash_cost_usd"):
            bucket[key] = round(bucket[key], 10)

    budget_cap = config.cost_cap_usd
    budget = {
        "cap_usd": budget_cap,
        "per_task_cap_usd": config.per_task_cap_usd,
        "est_cost_usd": round(spent_real, 10),
        "est_cash_usd": round(spent_cash, 10),
        "est_shadow_usd": round(spent_shadow, 10),
        "remaining_usd": None if budget_cap is None else round(budget_cap - spent_cash, 10),
        "pct_used": None if not budget_cap else round(100.0 * spent_cash / budget_cap, 2),
        "over_budget": over_budget,
    }

    rationale: list[dict[str, Any]] = []
    for entry in assignments:
        rationale.append(
            {
                "node_id": entry["node_id"],
                "zh": entry["why_zh"],
                "en": entry["why_en"],
                "factors": entry.get("score_breakdown") or {},
            }
        )
    if budget_cap is not None:
        rationale.append(
            {
                "node_id": "__budget__",
                "zh": f"预算上限 ${budget_cap:.2f}，预计现金 ${spent_cash:.4f}（{budget['pct_used']}%）；RealCost 合计 ${spent_real:.4f}。",
                "en": f"Budget cap ${budget_cap:.2f}; projected cash ${spent_cash:.4f} ({budget['pct_used']}%); total RealCost ${spent_real:.4f}.",
                "factors": {},
            }
        )
    if any(n.risk == "high" for n in graph.nodes):
        rationale.append(
            {
                "node_id": "__safety__",
                "zh": "高风险任务：计划只使用安全模式（无 bypass/full-access），合并 main 必须人类审批。",
                "en": "High-risk task: only safe modes are planned (no bypass/full-access); merging to main requires human approval.",
                "factors": {},
            }
        )

    if matrix.source == "fallback":
        warnings.append("能力矩阵来自内置先验（Paseo 不可用），请以 Paseo profiles 校准。")
    if unassigned:
        warnings.append("存在未能分配节点的任务，计划不完整。")
    if over_budget:
        warnings.append("计划预计超出预算上限，请调整模型或提高预算。")

    return {
        "ok": not unassigned,
        "assignments": assignments,
        "unassigned": unassigned,
        "est_cost": round(spent_real, 10),
        "est_cost_shadow": round(spent_shadow, 10),
        "est_cash_usd": round(spent_cash, 10),
        "budget": budget,
        "by_pool": by_pool,
        "rationale": rationale,
        "warnings": warnings,
        "waves": wave_groups,
        "human_approval_required": any(n.risk == "high" for n in graph.nodes) or any(
            n.type == "security_review" for n in graph.nodes
        ),
        "executed": False,
        "mode": "suggest",
        "capability_source": matrix.source,
    }


# Re-export Price for callers that build synthetic capabilities in tests/tools.
__all__ = [
    "CACHE_HIT_MIN",
    "CACHE_HIT_MAX",
    "CONTEXT_CLIFFS",
    "DEFAULT_WEIGHTS",
    "NON_OVERRIDABLE_VIOLATIONS",
    "RouterConfig",
    "PoolState",
    "Candidate",
    "build_pool_states",
    "clamp",
    "context_cliff_multiplier",
    "parse_cost_caps",
    "parse_router_weights",
    "real_cost",
    "real_cost_detail",
    "real_cost_for",
    "route_plan",
    "Price",
]
