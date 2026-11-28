"""Phase A planner glue: intake → taskgraph → agent_registry → router.

This is the only place that wires I/O (Paseo catalog, telemetry pools, DB meta)
into the pure router.  The output is always a *suggestion*: ``executed`` is
hard-coded to ``False`` and no Paseo ``create_agent`` call exists in Phase A.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .agent_registry import (
    CapabilityMatrix,
    PaseoCatalog,
    build_capability_matrix,
    load_paseo_catalog,
)
from .config import RuntimeSecrets, load_secrets
from .intake import IntakeResult, intake_from_goal
from .notifier import notify_event
from .router import RouterConfig, parse_cost_caps, parse_router_weights, route_plan
from .taskgraph import TASK_TYPES, GraphError, TaskGraph, decompose, graph_from_dict, validate
from .value_ledger import routing_adjustments

AUTOPILOT_LEVELS = ("suggest", "assisted", "auto")
MAX_GRAPH_NODES = 20


@dataclass
class PlanResult:
    ok: bool
    message: str
    goal: str
    project: str
    dag: dict[str, Any]
    assignments: list[dict[str, Any]]
    est_cost: float
    est_cash_usd: float
    est_cost_shadow: float
    rationale: list[dict[str, Any]]
    intake: dict[str, Any]
    waves: list[list[str]]
    budget: dict[str, Any]
    by_pool: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    unassigned: list[str] = field(default_factory=list)
    human_approval_required: bool = False
    autopilot_level: str = "suggest"
    capability_source: str = "unknown"
    paseo_hosts: list[dict[str, Any]] = field(default_factory=list)
    router_config: dict[str, Any] = field(default_factory=dict)
    executed: bool = False
    mode: str = "suggest"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "goal": self.goal,
            "project": self.project,
            "dag": self.dag,
            "assignments": self.assignments,
            "est_cost": self.est_cost,
            "est_cash_usd": self.est_cash_usd,
            "est_cost_shadow": self.est_cost_shadow,
            "rationale": self.rationale,
            "intake": self.intake,
            "waves": self.waves,
            "budget": self.budget,
            "by_pool": self.by_pool,
            "warnings": self.warnings,
            "unassigned": self.unassigned,
            "human_approval_required": self.human_approval_required,
            "autopilot_level": self.autopilot_level,
            "capability_source": self.capability_source,
            "paseo_hosts": self.paseo_hosts,
            "router_config": self.router_config,
            "executed": False,
            "mode": "suggest",
        }


def _load_feedback(db: Any) -> dict[tuple[str, str, str], float]:
    """Load durable observations, retaining legacy adjustments for unobserved arms."""
    if db is None:
        return {}
    learned = routing_adjustments(db) if hasattr(db, "_connect") else {}
    try:
        raw = db.get_meta("routing_feedback_json", "")
    except Exception:
        return learned
    if not raw:
        return learned
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return learned
    if not isinstance(data, dict):
        return learned
    out: dict[tuple[str, str, str], float] = {}
    for key, value in data.items():
        if not isinstance(key, str) or key.count("|") != 2:
            continue
        task_type, model, harness = key.split("|", 2)
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        out[(task_type, model, harness)] = max(-0.25, min(0.25, number))
    return {**out, **learned}


def parse_profile_map(raw: str | dict[str, Any] | None) -> dict[str, str]:
    """Parse ``FLEET_PROFILE_MAP`` (``implement=claude/claude-sonnet-5-5,review=codex/gpt-6.2-sol`` or JSON).

    Maps a task *type* to a preferred ``provider/model``.  It is only a soft pin: project hard
    rules (research never on Google compute, high-risk capability gate) still win in the router.
    """
    if not raw:
        return {}
    data: dict[str, Any]
    if isinstance(raw, dict):
        data = dict(raw)
    else:
        text = str(raw).strip()
        if text.startswith("{"):
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError:
                return {}
            data = loaded if isinstance(loaded, dict) else {}
        else:
            data = {}
            for part in text.split(","):
                if "=" in part:
                    key, value = part.split("=", 1)
                    data[key.strip()] = value.strip()
    out: dict[str, str] = {}
    for key, value in data.items():
        target = str(value or "").strip()
        if key in TASK_TYPES and "/" in target:
            out[str(key)] = target
    return out


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _graph_intake(graph: TaskGraph, goal: str, project: str) -> IntakeResult:
    target = goal or graph.goal or "custom graph"
    try:
        return intake_from_goal(target, project=project or graph.project)
    except ValueError:
        return IntakeResult(goal=target, project=project or graph.project)


def build_plan(
    goal: str,
    project: str = "",
    *,
    db: Any = None,
    ai_hub: Path | None = None,
    secrets: RuntimeSecrets | None = None,
    pools: list[dict[str, Any]] | None = None,
    catalog: PaseoCatalog | None = None,
    matrix: CapabilityMatrix | None = None,
    max_nodes: int = 6,
    graph_override: dict[str, Any] | None = None,
    model_overrides: dict[str, Any] | None = None,
    cost_cap_usd: float | None = None,
    per_task_cap_usd: float | None = None,
    max_concurrency: int | None = None,
) -> PlanResult:
    """Build an advisory orchestration plan.  Never executes anything."""
    secrets = secrets or load_secrets()
    goal = (goal or "").strip()
    warnings: list[str] = []

    # 1) Intake + DAG.
    if graph_override:
        try:
            graph = graph_from_dict(graph_override)
        except Exception as exc:
            return PlanResult(
                ok=False,
                message=f"图结构无效：{exc}",
                goal=goal,
                project=project,
                dag=dict(graph_override) if isinstance(graph_override, dict) else {},
                assignments=[],
                est_cost=0.0,
                est_cash_usd=0.0,
                est_cost_shadow=0.0,
                rationale=[],
                intake={},
                waves=[],
                budget={},
                warnings=[f"图结构无效：{exc}"],
            )
        if not goal:
            goal = graph.goal
        intake = _graph_intake(graph, goal, project)
    else:
        if not goal:
            raise ValueError("goal must not be empty")
        try:
            intake = intake_from_goal(goal, project=project)
            graph = decompose(goal, intake, max_nodes=max_nodes)
        except (GraphError, ValueError) as exc:
            return PlanResult(
                ok=False,
                message=f"拆解失败：{exc}",
                goal=goal,
                project=project,
                dag={},
                assignments=[],
                est_cost=0.0,
                est_cash_usd=0.0,
                est_cost_shadow=0.0,
                rationale=[],
                intake={},
                waves=[],
                budget={},
                warnings=[f"拆解失败：{exc}"],
            )

    if not goal:
        goal = graph.goal or intake.goal
    graph.goal = goal
    graph.project = project or graph.project or intake.project

    if len(graph.nodes) > MAX_GRAPH_NODES:
        warnings.append(f"图节点数 {len(graph.nodes)} 超过上限 {MAX_GRAPH_NODES}，请拆分目标。")
        return PlanResult(
            ok=False,
            message=f"图节点数超过上限 {MAX_GRAPH_NODES}",
            goal=goal,
            project=graph.project,
            dag=graph.to_dict(),
            assignments=[],
            est_cost=0.0,
            est_cash_usd=0.0,
            est_cost_shadow=0.0,
            rationale=[],
            intake=intake.to_dict(),
            waves=[],
            budget={},
            warnings=warnings,
        )

    issues = validate(graph)
    if issues:
        return PlanResult(
            ok=False,
            message="DAG 校验失败：" + "; ".join(issues),
            goal=goal,
            project=graph.project,
            dag=graph.to_dict(),
            assignments=[],
            est_cost=0.0,
            est_cash_usd=0.0,
            est_cost_shadow=0.0,
            rationale=[],
            intake=intake.to_dict(),
            waves=[],
            budget={},
            warnings=_dedupe(warnings + issues),
        )

    # 2) Live quota pools (optional; offline planning still works).
    if pools is None:
        pools = []
        if db is not None and ai_hub is not None:
            try:
                from .telemetry import collect_cockpit_snapshot

                snap = collect_cockpit_snapshot(db, ai_hub, force=False)
                pools = list(snap.get("pools") or [])
            except Exception as exc:  # telemetry must never block a plan
                warnings.append(f"实时遥测不可用（{type(exc).__name__}），按无配额信号规划。")

    # 3) Capability matrix.
    catalog = catalog or load_paseo_catalog(secrets)
    feedback = _load_feedback(db)
    exclude_providers = {
        p.strip().lower()
        for p in str(getattr(secrets, "router_exclude_providers", "claude") or "").replace(";", ",").split(",")
        if p.strip()
    }
    if matrix is None:
        matrix = build_capability_matrix(catalog, feedback=feedback, exclude_providers=exclude_providers)
    elif feedback:
        matrix = replace(matrix, feedback={**matrix.feedback, **feedback})

    # 4) Router config / budgets.
    caps = parse_cost_caps(getattr(secrets, "cost_caps", ""))
    total_cap = cost_cap_usd if cost_cap_usd is not None else caps.get("total_usd")
    per_task_cap = per_task_cap_usd if per_task_cap_usd is not None else caps.get("per_task_usd")
    if total_cap is not None and total_cap < 0:
        total_cap = 0.0
    if per_task_cap is not None and per_task_cap < 0:
        per_task_cap = 0.0
    weights = parse_router_weights(getattr(secrets, "router_weights", ""))
    concurrency = max(1, int(max_concurrency if max_concurrency is not None else secrets.max_concurrency))
    # FLEET_PROFILE_MAP pins by task type; explicit per-node overrides win over the pin.
    pins = parse_profile_map(getattr(secrets, "profile_map", ""))
    effective_overrides: dict[str, Any] = {}
    for node in graph.nodes:
        if node.type in pins:
            effective_overrides[node.id] = pins[node.type]
    effective_overrides.update(model_overrides or {})
    config = RouterConfig(
        weights=weights,
        max_concurrency=concurrency,
        cost_cap_usd=total_cap,
        per_task_cap_usd=per_task_cap,
        model_overrides=effective_overrides,
    )

    # 5) Route.
    routed = route_plan(graph, matrix, pools=pools, config=config)

    autopilot = str(getattr(secrets, "autopilot_level", "suggest") or "suggest").lower()
    if autopilot not in AUTOPILOT_LEVELS:
        autopilot = "suggest"
    if autopilot != "suggest":
        warnings.append("planner 只出计划；assisted/auto 下请用 `pro dispatch --run` 或驾驶舱显式派发（默认干跑）。")
    if not bool(getattr(secrets, "router_enabled", False)):
        warnings.append("FLEET_ROUTER_ENABLED=0：本次为手动预览，未开启任何自动执行。")

    warnings.extend(graph.warnings)
    warnings.extend(matrix.warnings)
    warnings.extend(routed.get("warnings") or [])
    warnings = _dedupe(warnings)

    ok = bool(routed.get("ok"))
    est_cost = float(routed.get("est_cost") or 0.0)
    est_cash = float(routed.get("est_cash_usd") or 0.0)
    budget = dict(routed.get("budget") or {})
    if ok:
        pct = budget.get("pct_used")
        pct_text = f"{pct:.1f}%" if isinstance(pct, (int, float)) else "无上限"
        message = (
            f"已生成建议式编排：{len(graph.nodes)} 节点 / {len(routed.get('assignments') or [])} 分工 · "
            f"RealCost ${est_cost:.4f} · 现金 ${est_cash:.4f} · 预算 {pct_text}（仅计划，不执行）"
        )
    else:
        message = "编排计划不完整：" + ("; ".join(routed.get("unassigned") or []) or "存在未分配节点")

    return PlanResult(
        ok=ok,
        message=message,
        goal=goal,
        project=graph.project,
        dag=graph.to_dict(),
        assignments=list(routed.get("assignments") or []),
        est_cost=est_cost,
        est_cash_usd=est_cash,
        est_cost_shadow=float(routed.get("est_cost_shadow") or 0.0),
        rationale=list(routed.get("rationale") or []),
        intake=intake.to_dict(),
        waves=list(routed.get("waves") or []),
        budget=budget,
        by_pool=dict(routed.get("by_pool") or {}),
        warnings=warnings,
        unassigned=list(routed.get("unassigned") or []),
        human_approval_required=bool(routed.get("human_approval_required")),
        autopilot_level=autopilot,
        capability_source=str(routed.get("capability_source") or matrix.source),
        router_config={
            "weights": dict(weights),
            "max_concurrency": concurrency,
            "cost_cap_usd": total_cap,
            "per_task_cap_usd": per_task_cap,
            "cache_hit": config.cache_hit,
            "research_google_allowed": config.allow_google_for_research,
        },
        paseo_hosts=catalog.hosts,
        executed=False,
        mode="suggest",
    )


def load_last_plan(db: Any) -> dict[str, Any] | None:
    """Return the last plan persisted by the cockpit, if any."""
    if db is None:
        return None
    try:
        raw = db.get_meta("last_plan_json", "")
    except Exception:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def persist_plan(db: Any, plan: PlanResult, *, secrets: RuntimeSecrets | None = None) -> None:
    """Persist the latest preview so the cockpit can re-render it."""
    if db is None:
        return
    payload = json.dumps(plan.to_dict(), ensure_ascii=False)
    db.set_meta("last_plan_json", payload[:200_000])
    if plan.ok and secrets is not None:
        body = f"{plan.project or 'plan'} · {len(plan.assignments)} 节点 · RealCost ${plan.est_cost:.4f}"
        notify_event(secrets, "PLAN_READY", body)
