"""Phase A tests: intake -> taskgraph -> agent_registry -> router -> planner -> cockpit/CLI.

Phase A is advisory: every test also asserts that nothing is executed.
All Paseo / telemetry I/O is replaced by injected fakes (no subprocess, no network).
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT) not in sys.path:
    sys.path.insert(0, str(HUB_ROOT))

from fleet_hub import agent_registry, cli
from fleet_hub.agent_registry import (
    Capability,
    CapabilityMatrix,
    Price,
    build_capability_matrix,
    fallback_catalog,
    invalidate_catalog_cache,
    load_paseo_catalog,
)
from fleet_hub.cockpit import CockpitServer
from fleet_hub.cockpit_ui import render_plan_section, STRINGS
from fleet_hub.config import RuntimeSecrets
from fleet_hub.db import FleetDB
from fleet_hub.intake import classify_goal, estimate_context_tokens, intake_from_goal
from fleet_hub.planner import build_plan, load_last_plan, parse_profile_map, persist_plan
from fleet_hub.router import (
    RouterConfig,
    build_pool_states,
    context_cliff_multiplier,
    parse_cost_caps,
    parse_router_weights,
    real_cost,
    real_cost_detail,
    route_plan,
)
from fleet_hub.taskgraph import (
    CycleError,
    DuplicateNodeError,
    GraphError,
    MissingDependencyError,
    TaskGraph,
    TaskNode,
    critical_path,
    decompose,
    detect_cycle,
    graph_from_dict,
    topological_order,
    validate,
    waves,
)

CHEAP = Price(0.1, 0.01, 0.5)


def make_cap(
    provider: str,
    model: str,
    *,
    pool: str = "external",
    fit: dict[str, float] | None = None,
    price: Price = CHEAP,
    research_safe: bool | None = None,
    high_risk: bool = True,
    speed: float = 0.8,
    window: int = 1_000_000,
) -> Capability:
    if research_safe is None:
        research_safe = not (provider == "antigravity" or pool.startswith("agy_"))
    return Capability(
        provider=provider,
        model=model,
        harness=provider,
        label=model,
        fit=dict(fit or {}),
        speed=speed,
        reasoning=0.9,
        context_window=window,
        prices=price,
        pool=pool,
        research_safe=research_safe,
        supports_high_risk=high_risk,
    )


def matrix_of(*caps: Capability) -> CapabilityMatrix:
    return CapabilityMatrix(capabilities=list(caps), source="test")


def node(node_id: str, node_type: str = "implement", deps: list[str] | None = None, **kw) -> TaskNode:
    return TaskNode(id=node_id, title=node_id, type=node_type, depends_on=list(deps or []), **kw)


def fake_runner(args: list[str]):
    if args[:2] == ["provider", "ls"]:
        return [
            {"provider": "claude", "status": "available", "enabled": True},
            {"provider": "codex", "status": "unavailable", "enabled": True},
            {"provider": "pi", "status": "available", "enabled": False},
        ]
    if args[:2] == ["provider", "models"]:
        return [{"id": "claude-sonnet-5-5", "model": "Sonnet 5.5"}]
    return None


class TestTaskGraph(unittest.TestCase):
    def test_topological_order_and_waves(self) -> None:
        g = TaskGraph(
            goal="x",
            nodes=[node("d", deps=["b", "c"]), node("a", "spec"), node("b", deps=["a"]), node("c", deps=["a"])],
        )
        order = topological_order(g)
        self.assertEqual(order[0], "a")
        self.assertEqual(order[-1], "d")
        self.assertLess(order.index("b"), order.index("d"))
        self.assertEqual(waves(g), [["a"], ["b", "c"], ["d"]])
        self.assertEqual(critical_path(g)[0], "a")
        self.assertEqual(critical_path(g)[-1], "d")

    def test_cycle_detection(self) -> None:
        g = TaskGraph(goal="x", nodes=[node("a", deps=["c"]), node("b", deps=["a"]), node("c", deps=["b"])])
        cycle = detect_cycle(g)
        self.assertIsNotNone(cycle)
        self.assertEqual(cycle[0], cycle[-1])
        self.assertTrue(any("cycle" in issue for issue in validate(g)))
        with self.assertRaises(CycleError):
            topological_order(g)
        self.assertIsNone(detect_cycle(TaskGraph(goal="x", nodes=[node("a"), node("b", deps=["a"])])))

    def test_self_loop_duplicate_and_missing_dependency(self) -> None:
        self.assertTrue(any("itself" in i for i in validate(TaskGraph(goal="x", nodes=[node("a", deps=["a"])]))))
        dup = TaskGraph(goal="x", nodes=[node("a"), node("a")])
        self.assertTrue(any("duplicate" in i for i in validate(dup)))
        with self.assertRaises(DuplicateNodeError):
            topological_order(dup)
        miss = TaskGraph(goal="x", nodes=[node("a", deps=["ghost"])])
        self.assertTrue(any("unknown" in i for i in validate(miss)))
        with self.assertRaises(MissingDependencyError):
            topological_order(miss)

    def test_from_dict_accepts_edges_and_rejects_bad_input(self) -> None:
        g = graph_from_dict(
            {
                "goal": "g",
                "nodes": [{"id": "a", "type": "spec"}, {"id": "b", "type": "implement"}],
                "edges": [["a", "b"]],
            }
        )
        self.assertEqual(g.node("b").depends_on, ["a"])
        for bad in (
            {"nodes": []},
            {"nodes": [{"id": "a", "type": "nonsense"}]},
            {"nodes": [{"id": "a"}], "edges": [["a", "zzz"]]},
            "not-a-dict",
        ):
            with self.assertRaises(GraphError):
                graph_from_dict(bad)  # type: ignore[arg-type]

    def test_read_only_nodes_never_get_write_whitelist(self) -> None:
        n = node("r", "review", allowed_files=["fleet_hub/**/*.py"])
        self.assertEqual(n.allowed_files, [])
        w = node("w", "implement", allowed_files=["fleet_hub/**/*.py"])
        self.assertEqual(w.allowed_files, ["fleet_hub/**/*.py"])

    def test_decompose_carries_acceptance_whitelist_and_is_acyclic(self) -> None:
        goal = "实现 CSV 导出功能并补充文档"
        g = decompose(goal, intake_from_goal(goal))
        self.assertEqual(validate(g), [])
        types = [n.type for n in g.nodes]
        self.assertIn("implement", types)
        self.assertIn("test", types)
        self.assertIn("review", types)
        impl = g.node("implement")
        self.assertTrue(impl.acceptance)
        self.assertTrue(impl.allowed_files)
        for n in g.nodes:
            if n.type in ("spec", "review", "analysis", "research", "security_review"):
                self.assertEqual(n.allowed_files, [], n.id)

    def test_decompose_never_drops_security_review(self) -> None:
        goal = "为登录接口增加 OAuth 鉴权，注意 CSRF 与密钥管理"
        for cap in (4, 5, 6, 20):
            g = decompose(goal, intake_from_goal(goal), max_nodes=cap)
            self.assertIn("security_review", [n.type for n in g.nodes], cap)
            self.assertEqual(validate(g), [])
            self.assertLessEqual(len(g.nodes), max(cap, 5))  # security may exceed a too-small cap by one

    def test_decompose_templates_by_kind(self) -> None:
        for goal, expect in (
            ("调研 gpt-researcher 与同类工具对比", "research"),
            ("修复登录报错 bug", "bugfix"),
            ("重构 router 模块", "refactor"),
            ("为 db 模块补充单测覆盖率", "test"),
            ("撰写 README 教程文档", "docs"),
        ):
            g = decompose(goal, intake_from_goal(goal))
            self.assertIn(expect, [n.type for n in g.nodes], goal)
            self.assertEqual(validate(g), [], goal)


class TestIntake(unittest.TestCase):
    def test_empty_goal_rejected(self) -> None:
        with self.assertRaises(ValueError):
            classify_goal("   ")

    def test_research_goal_carries_no_google_compute_rule(self) -> None:
        res = classify_goal("调研 Deep Research 的最新方案")
        self.assertTrue(res.research_sensitive)
        self.assertEqual(res.task_kind, "research")
        self.assertFalse(res.constraints["allow_google_research"])
        self.assertTrue(any("Google" in r for r in res.requirements))

    def test_security_and_high_risk_goals(self) -> None:
        res = classify_goal("修复 OAuth token 泄露漏洞")
        self.assertTrue(res.security_sensitive)
        self.assertEqual(res.risk, "high")
        self.assertTrue(res.constraints["human_merge_required"])
        self.assertFalse(res.constraints["execution_allowed"])
        self.assertEqual(res.constraints["autopilot_level"], "suggest")

    def test_short_ascii_keywords_do_not_match_inside_words(self) -> None:
        res = classify_goal("build the guide quickly")
        self.assertNotIn("ui", res.keywords)
        self.assertNotEqual(res.task_kind, "ui")

    def test_context_estimate_triggers_cliff_for_large_repos(self) -> None:
        self.assertGreater(estimate_context_tokens("全仓库重构，迁移整个 monorepo"), 200_000)
        self.assertLess(estimate_context_tokens("fix typo"), 20_000)


class TestRealCost(unittest.TestCase):
    def test_formula(self) -> None:
        # [I(1-h)W + I*h*R + O*P] / 1e6 with I=100k, O=10k, W=3, R=0.3, P=15, h=0.95
        self.assertAlmostEqual(real_cost(100_000, 10_000, 3.0, 0.3, 15.0, cache_hit=0.95), 0.1935, places=9)

    def test_cache_hit_is_clamped_to_90_98(self) -> None:
        low = real_cost_detail(100_000, 0, 3.0, 0.3, 15.0, cache_hit=0.5)
        high = real_cost_detail(100_000, 0, 3.0, 0.3, 15.0, cache_hit=1.0)
        self.assertEqual(low["cache_hit"], 0.9)
        self.assertTrue(low["cache_hit_clamped"])
        self.assertEqual(high["cache_hit"], 0.98)
        self.assertGreater(low["total_usd"], high["total_usd"])

    def test_context_cliffs(self) -> None:
        self.assertEqual(context_cliff_multiplier(200_000), 1.0)
        self.assertEqual(context_cliff_multiplier(200_001), 1.5)
        self.assertEqual(context_cliff_multiplier(272_000), 1.5)
        self.assertEqual(context_cliff_multiplier(272_001), 2.0)
        base = real_cost(250_000, 0, 3.0, 0.3, 15.0, context_tokens=190_000)
        cliff = real_cost(250_000, 0, 3.0, 0.3, 15.0, context_tokens=210_000)
        self.assertAlmostEqual(cliff, base * 1.5, places=9)

    def test_parsers(self) -> None:
        self.assertEqual(parse_cost_caps("per_task=0.5,total=3"), {"per_task_usd": 0.5, "total_usd": 3.0})
        self.assertEqual(parse_cost_caps('{"total": 1.25}')["total_usd"], 1.25)
        self.assertEqual(parse_cost_caps("garbage"), {"per_task_usd": None, "total_usd": None})
        w = parse_router_weights("fit=1,cost=0.5,bogus=9,speed=-1")
        self.assertEqual(w["fit"], 1.0)
        self.assertEqual(w["cost"], 0.5)
        self.assertNotIn("bogus", w)
        self.assertEqual(w["speed"], 0.1)  # negative rejected -> default kept


class TestRouter(unittest.TestCase):
    def one_node(self, node_type: str = "implement", **kw) -> TaskGraph:
        return TaskGraph(goal="g", nodes=[node("n", node_type, **kw)])

    def test_picks_best_fit_and_never_executes(self) -> None:
        a = make_cap("claude", "strong", fit={"implement": 0.95})
        b = make_cap("codex", "weak", fit={"implement": 0.6})
        out = route_plan(self.one_node(), matrix_of(a, b))
        self.assertTrue(out["ok"])
        self.assertFalse(out["executed"])
        self.assertEqual(out["mode"], "suggest")
        self.assertEqual(out["assignments"][0]["model"], "strong")
        self.assertTrue(out["assignments"][0]["why_zh"])
        self.assertTrue(out["assignments"][0]["why_en"])
        self.assertIn("alternatives", out["assignments"][0])

    def test_deterministic(self) -> None:
        caps = [make_cap("claude", "a", fit={"implement": 0.8}), make_cap("codex", "b", fit={"implement": 0.8})]
        first = route_plan(self.one_node(), matrix_of(*caps))
        second = route_plan(self.one_node(), matrix_of(*caps))
        self.assertEqual(first, second)

    def test_cost_penalty_prefers_cheaper_when_fit_equal(self) -> None:
        pricey = make_cap("claude", "pricey", fit={"implement": 0.85}, price=Price(15.0, 1.5, 75.0))
        cheap = make_cap("codex", "cheap", fit={"implement": 0.85}, price=Price(0.5, 0.05, 2.0))
        out = route_plan(self.one_node(input_tokens=200_000, output_tokens=30_000), matrix_of(pricey, cheap))
        self.assertEqual(out["assignments"][0]["model"], "cheap")

    def test_research_never_uses_google_pool_even_if_best_fit_or_overridden(self) -> None:
        google = make_cap("antigravity", "gemini", pool="agy_gemini_weekly", fit={"research": 0.99})
        own = make_cap("codex", "own", fit={"research": 0.7})
        g = self.one_node("research")
        out = route_plan(g, matrix_of(google, own))
        self.assertEqual(out["assignments"][0]["provider"], "codex")

        forced = route_plan(
            g,
            matrix_of(google, own),
            config=RouterConfig(model_overrides={"n": "antigravity/gemini"}),
        )
        self.assertEqual(forced["assignments"][0]["provider"], "codex")
        self.assertFalse(forced["assignments"][0]["manual_override"])
        self.assertTrue(any("不可覆盖" in w for w in forced["warnings"]))

        only_google = route_plan(g, matrix_of(google))
        self.assertFalse(only_google["ok"])
        self.assertEqual(only_google["unassigned"], ["n"])

    def test_security_review_must_be_heterogeneous(self) -> None:
        a = make_cap("claude", "a", fit={"implement": 0.95, "security_review": 0.99})
        b = make_cap("codex", "b", fit={"implement": 0.6, "security_review": 0.85})
        g = TaskGraph(goal="g", nodes=[node("impl"), node("sec", "security_review", deps=["impl"], risk="high")])
        out = route_plan(g, matrix_of(a, b))
        by = {x["node_id"]: x for x in out["assignments"]}
        self.assertEqual(by["impl"]["provider"], "claude")
        self.assertEqual(by["sec"]["provider"], "codex")
        self.assertTrue(out["human_approval_required"])

    def test_security_review_warns_when_no_heterogeneous_provider(self) -> None:
        a = make_cap("claude", "a", fit={"implement": 0.95, "security_review": 0.99})
        g = TaskGraph(goal="g", nodes=[node("impl"), node("sec", "security_review", deps=["impl"], risk="high")])
        out = route_plan(g, matrix_of(a))
        self.assertTrue(any("异构" in w for w in out["warnings"]))

    def test_high_risk_requires_capable_harness(self) -> None:
        capable = make_cap("claude", "ok", fit={"implement": 0.7})
        incapable = make_cap("misc", "no", fit={"implement": 0.99}, high_risk=False)
        out = route_plan(self.one_node(risk="high"), matrix_of(capable, incapable))
        self.assertEqual(out["assignments"][0]["provider"], "claude")
        self.assertNotIn(out["assignments"][0]["mode"], ("bypassPermissions", "full-access", "bypass", "dangerous"))
        self.assertTrue(any("高风险" in r["zh"] for r in out["rationale"]))

    def test_never_plans_unsafe_modes(self) -> None:
        caps = [make_cap(p, f"{p}-m", fit={"implement": 0.9}) for p in ("claude", "codex", "antigravity", "pi")]
        for cap in caps:
            for risk in ("low", "high"):
                for ntype in ("implement", "review"):
                    out = route_plan(self.one_node(ntype, risk=risk), matrix_of(cap))
                    self.assertNotIn(
                        out["assignments"][0]["mode"],
                        ("bypassPermissions", "full-access", "bypass", "dangerous"),
                    )

    def test_per_task_cap_prefers_cheaper_candidate(self) -> None:
        pricey = make_cap("claude", "pricey", fit={"implement": 0.99}, price=Price(15.0, 1.5, 75.0))
        cheap = make_cap("codex", "cheap", fit={"implement": 0.7}, price=Price(0.5, 0.05, 2.0))
        g = self.one_node(input_tokens=100_000, output_tokens=10_000)
        unconstrained = route_plan(g, matrix_of(pricey, cheap))
        self.assertEqual(unconstrained["assignments"][0]["model"], "pricey")
        capped = route_plan(g, matrix_of(pricey, cheap), config=RouterConfig(per_task_cap_usd=0.05))
        self.assertEqual(capped["assignments"][0]["model"], "cheap")

    def test_total_cap_flags_over_budget_but_local_is_free(self) -> None:
        paid = make_cap("codex", "paid", fit={"implement": 0.9}, price=Price(5.0, 0.5, 20.0))
        out = route_plan(
            self.one_node(input_tokens=100_000, output_tokens=10_000),
            matrix_of(paid),
            config=RouterConfig(cost_cap_usd=0.01),
        )
        self.assertTrue(out["budget"]["over_budget"])
        self.assertTrue(any("预算" in w for w in out["warnings"]))
        self.assertGreater(out["est_cash_usd"], 0.01)

        local = make_cap("pi", "local", pool="local", fit={"implement": 0.9}, price=Price(5.0, 0.5, 20.0))
        free = route_plan(
            self.one_node(input_tokens=100_000, output_tokens=10_000),
            matrix_of(local),
            config=RouterConfig(cost_cap_usd=0.01),
        )
        self.assertFalse(free["budget"]["over_budget"])
        self.assertEqual(free["est_cash_usd"], 0.0)
        self.assertGreater(free["est_cost"], 0.0)  # RealCost is still reported

    def test_protected_pool_is_avoided(self) -> None:
        agy = make_cap("antigravity", "claude-x", pool="agy_claude_5h", fit={"implement": 0.99})
        ext = make_cap("codex", "ext", fit={"implement": 0.8})
        pools = [{"pool": "agy_claude_5h", "pct": 5.0}]
        self.assertTrue(build_pool_states(pools)["agy_claude_5h"].protected)
        out = route_plan(self.one_node(), matrix_of(agy, ext), pools=pools)
        self.assertEqual(out["assignments"][0]["provider"], "codex")
        healthy = route_plan(self.one_node(), matrix_of(agy, ext), pools=[{"pool": "agy_claude_5h", "pct": 80.0}])
        self.assertEqual(healthy["assignments"][0]["provider"], "antigravity")

    def test_burn_urgency_raises_score_of_expiring_pool(self) -> None:
        a = make_cap("antigravity", "g", pool="agy_gemini_weekly", fit={"implement": 0.8})
        out_idle = route_plan(self.one_node(), matrix_of(a), pools=[{"pool": "agy_gemini_weekly", "pct": 90.0}])
        out_hot = route_plan(
            self.one_node(),
            matrix_of(a),
            pools=[
                {
                    "pool": "agy_gemini_weekly",
                    "pct": 40.0,
                    "meta": {"window_weekly": {"days_left": 1}},
                }
            ],
        )
        self.assertGreater(out_hot["assignments"][0]["urgency"], out_idle["assignments"][0]["urgency"])
        self.assertGreater(out_hot["assignments"][0]["score"], out_idle["assignments"][0]["score"])

    def test_manual_override_is_kept_and_unknown_override_falls_back(self) -> None:
        a = make_cap("claude", "best", fit={"implement": 0.95})
        b = make_cap("codex", "pick", fit={"implement": 0.6})
        out = route_plan(
            self.one_node(), matrix_of(a, b), config=RouterConfig(model_overrides={"n": "codex/pick"})
        )
        self.assertEqual(out["assignments"][0]["model"], "pick")
        self.assertTrue(out["assignments"][0]["manual_override"])
        ghost = route_plan(
            self.one_node(), matrix_of(a, b), config=RouterConfig(model_overrides={"n": "codex/ghost"})
        )
        self.assertEqual(ghost["assignments"][0]["model"], "best")
        self.assertTrue(any("不在能力矩阵" in w for w in ghost["warnings"]))

    def test_empty_matrix_is_not_ok(self) -> None:
        out = route_plan(self.one_node(), matrix_of())
        self.assertFalse(out["ok"])
        self.assertEqual(out["unassigned"], ["n"])
        self.assertFalse(out["executed"])

    def test_context_window_is_hard_constraint(self) -> None:
        small = make_cap("claude", "small", fit={"implement": 0.99}, window=100_000)
        big = make_cap("codex", "big", fit={"implement": 0.5}, window=1_000_000)
        out = route_plan(self.one_node(context_tokens=150_000, input_tokens=150_000), matrix_of(small, big))
        self.assertEqual(out["assignments"][0]["model"], "big")
        self.assertEqual(out["assignments"][0]["context_cliff_multiplier"], 1.0)

    def test_context_cliff_reflected_in_assignment_cost(self) -> None:
        cap = make_cap("codex", "c", fit={"implement": 0.9}, price=Price(5.0, 0.5, 20.0))
        low = route_plan(self.one_node(input_tokens=150_000, context_tokens=150_000), matrix_of(cap))
        high = route_plan(self.one_node(input_tokens=150_000, context_tokens=300_000), matrix_of(cap))
        self.assertEqual(high["assignments"][0]["context_cliff_multiplier"], 2.0)
        self.assertAlmostEqual(
            high["assignments"][0]["real_cost_usd"], low["assignments"][0]["real_cost_usd"] * 2.0, places=8
        )

    def test_concurrency_penalty_in_wide_wave(self) -> None:
        cap = make_cap("claude", "only", fit={"analysis": 0.9})
        g = TaskGraph(goal="g", nodes=[node(f"n{i}", "analysis") for i in range(3)])
        out = route_plan(g, matrix_of(cap), config=RouterConfig(max_concurrency=1))
        self.assertTrue(any("concurrency" in w or "并发" in w for w in out["warnings"]))

    def test_feedback_shifts_fit(self) -> None:
        a = make_cap("claude", "a", fit={"implement": 0.8})
        b = make_cap("codex", "b", fit={"implement": 0.8})
        base = route_plan(self.one_node(), matrix_of(a, b))
        winner = base["assignments"][0]["model"]
        loser = "b" if winner == "a" else "a"
        loser_harness = "codex" if loser == "b" else "claude"
        boosted = route_plan(
            self.one_node(),
            matrix_of(a, b),
            config=RouterConfig(feedback={("implement", loser, loser_harness): 0.2}),
        )
        self.assertEqual(boosted["assignments"][0]["model"], loser)


class TestAgentRegistry(unittest.TestCase):
    def tearDown(self) -> None:
        invalidate_catalog_cache()

    def test_fallback_catalog_matrix_is_keyed_by_task_model_harness(self) -> None:
        m = build_capability_matrix(fallback_catalog())
        self.assertEqual(m.source, "fallback")
        shape = m.as_matrix()
        self.assertIn("implement", shape)
        some_model = next(iter(shape["implement"]))
        self.assertIsInstance(shape["implement"][some_model], dict)  # {harness: fit}
        for cap in m.capabilities:
            for score in cap.fit.values():
                self.assertTrue(0.0 <= score <= 1.0)

    def test_antigravity_is_never_research_safe(self) -> None:
        m = build_capability_matrix(fallback_catalog())
        agy = [c for c in m.capabilities if c.provider == "antigravity"]
        self.assertTrue(agy)
        self.assertTrue(all(not c.research_safe for c in agy))
        external = [c for c in m.capabilities if c.pool == "external"]
        self.assertTrue(all(c.research_safe for c in external))

    def test_load_catalog_from_paseo_runner_and_profile_notes(self) -> None:
        profiles = [
            {
                "name": "reviewer",
                "provider": "claude",
                "model": "claude-sonnet-5-5",
                "notes": "Use for code review and security audit",
            }
        ]
        catalog = load_paseo_catalog(runner=fake_runner, profiles=profiles)
        self.assertEqual(catalog.source, "paseo")
        m = build_capability_matrix(catalog)
        # codex is 'unavailable', pi is disabled -> only claude survives
        self.assertEqual({c.provider for c in m.capabilities}, {"claude"})
        cap = m.capabilities[0]
        self.assertEqual(cap.profile, "reviewer")
        baseline = build_capability_matrix(fallback_catalog()).find("claude", "claude-sonnet-5-5")
        self.assertGreater(cap.fit["security_review"], baseline.fit["security_review"])
        self.assertAlmostEqual(cap.fit["test"], baseline.fit["test"])

    def test_short_note_terms_do_not_match_inside_words(self) -> None:
        notes = "Handles equal splits with specific decisions"  # contains 'qa', 'ci' substrings only
        boosted = agent_registry._apply_notes({"test": 0.5, "infra": 0.5}, notes)
        self.assertEqual(boosted["test"], 0.5)
        self.assertEqual(boosted["infra"], 0.5)

    def test_negative_notes_do_not_boost(self) -> None:
        fit = {"research": 0.5}
        self.assertEqual(agent_registry._apply_notes(fit, "do not use for research"), fit)

    def test_runner_without_providers_falls_back_offline(self) -> None:
        catalog = load_paseo_catalog(runner=lambda _args: None, profiles=[])
        self.assertEqual(catalog.source, "fallback")
        self.assertTrue(build_capability_matrix(catalog).capabilities)

    def test_missing_paseo_binary_falls_back(self) -> None:
        with mock.patch.object(agent_registry, "resolve_tool_bin", return_value=None):
            catalog = load_paseo_catalog(use_cache=False)
        self.assertEqual(catalog.source, "fallback")
        self.assertTrue(any("paseo" in w.lower() for w in catalog.warnings))


class TestPlanner(unittest.TestCase):
    def tearDown(self) -> None:
        invalidate_catalog_cache()

    def plan(self, goal: str, **kw):
        return build_plan(
            goal,
            secrets=RuntimeSecrets(),
            pools=[],
            catalog=fallback_catalog(),
            **kw,
        )

    def test_plan_end_to_end_is_advisory(self) -> None:
        res = self.plan("实现 CSV 导出功能并补充文档")
        d = res.to_dict()
        self.assertTrue(res.ok, res.message)
        self.assertFalse(d["executed"])
        self.assertEqual(d["mode"], "suggest")
        self.assertEqual(len(d["assignments"]), len(d["dag"]["nodes"]))
        self.assertTrue(d["waves"])
        self.assertGreater(d["est_cost"], 0.0)
        self.assertTrue(d["rationale"])
        for a in d["assignments"]:
            self.assertTrue(a["why_zh"])
            self.assertTrue(a["acceptance"] or a["type"] in ("spec", "analysis"))
        json.dumps(d)  # fully JSON-serialisable

    def test_default_cost_caps_apply(self) -> None:
        res = self.plan("实现 CSV 导出功能")
        self.assertEqual(res.router_config["cost_cap_usd"], 3.0)
        self.assertEqual(res.router_config["per_task_cap_usd"], 0.5)
        self.assertFalse(res.router_config["research_google_allowed"])
        explicit = self.plan("实现 CSV 导出功能", cost_cap_usd=1.0, per_task_cap_usd=0.1)
        self.assertEqual(explicit.router_config["cost_cap_usd"], 1.0)

    def test_empty_goal_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.plan("   ")

    def test_cyclic_graph_override_is_rejected(self) -> None:
        graph = {
            "goal": "g",
            "nodes": [
                {"id": "a", "type": "implement", "depends_on": ["b"]},
                {"id": "b", "type": "implement", "depends_on": ["a"]},
            ],
        }
        res = self.plan("", graph_override=graph)
        self.assertFalse(res.ok)
        self.assertIn("cycle", res.message)
        self.assertEqual(res.assignments, [])

    def test_invalid_graph_override_is_rejected(self) -> None:
        res = self.plan("", graph_override={"nodes": [{"id": "a", "type": "nonsense"}]})
        self.assertFalse(res.ok)
        self.assertIn("图结构无效", res.message)

    def test_oversized_graph_is_rejected(self) -> None:
        nodes = [{"id": f"n{i}", "type": "analysis"} for i in range(25)]
        res = self.plan("big", graph_override={"goal": "big", "nodes": nodes})
        self.assertFalse(res.ok)

    def test_research_plan_never_assigns_google_pool(self) -> None:
        res = self.plan("调研 gpt-researcher 与同类工具对比")
        self.assertTrue(res.ok, res.message)
        research = next(a for a in res.assignments if a["type"] == "research")
        self.assertNotEqual(research["provider"], "antigravity")
        self.assertFalse(research["pool"].startswith("agy_"))

    def test_security_plan_has_heterogeneous_review_and_human_gate(self) -> None:
        res = self.plan("为登录接口增加 OAuth 鉴权并防 CSRF")
        self.assertTrue(res.ok, res.message)
        by = {a["type"]: a for a in res.assignments}
        self.assertIn("security_review", by)
        self.assertNotEqual(by["security_review"]["provider"], by["implement"]["provider"])
        self.assertTrue(res.human_approval_required)

    def test_model_overrides_and_profile_map(self) -> None:
        base = self.plan("实现 CSV 导出功能")
        impl = next(a for a in base.assignments if a["type"] == "implement")
        alt = next(a for a in impl["alternatives"] if f"{a['provider']}/{a['model']}" != f"{impl['provider']}/{impl['model']}")
        target = f"{alt['provider']}/{alt['model']}"
        res = self.plan("实现 CSV 导出功能", model_overrides={"implement": target})
        picked = next(a for a in res.assignments if a["node_id"] == "implement")
        self.assertEqual(f"{picked['provider']}/{picked['model']}", target)
        self.assertTrue(picked["manual_override"])

        pinned = build_plan(
            "实现 CSV 导出功能",
            secrets=RuntimeSecrets(profile_map=f"implement={target}"),
            pools=[],
            catalog=fallback_catalog(),
        )
        picked2 = next(a for a in pinned.assignments if a["node_id"] == "implement")
        self.assertEqual(f"{picked2['provider']}/{picked2['model']}", target)

    def test_parse_profile_map(self) -> None:
        self.assertEqual(parse_profile_map("implement=claude/x, review=codex/y"), {"implement": "claude/x", "review": "codex/y"})
        self.assertEqual(parse_profile_map('{"test": "pi/z"}'), {"test": "pi/z"})
        self.assertEqual(parse_profile_map("bogus=claude/x,implement=nomodel"), {})
        self.assertEqual(parse_profile_map(""), {})

    def test_persist_and_load_last_plan(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-db-") as td:
            db = FleetDB(Path(td) / "t.sqlite")
            self.assertIsNone(load_last_plan(db))
            res = self.plan("实现 CSV 导出功能")
            persist_plan(db, res)
            loaded = load_last_plan(db)
            self.assertEqual(loaded["goal"], res.goal)
            self.assertFalse(loaded["executed"])

    def test_telemetry_failure_never_blocks_plan(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-db-") as td:
            db = FleetDB(Path(td) / "t.sqlite")
            with mock.patch("fleet_hub.telemetry.collect_cockpit_snapshot", side_effect=RuntimeError("boom")):
                res = build_plan(
                    "实现 CSV 导出功能",
                    db=db,
                    ai_hub=Path(td),
                    secrets=RuntimeSecrets(),
                    catalog=fallback_catalog(),
                )
        self.assertTrue(res.ok)
        self.assertTrue(any("遥测不可用" in w for w in res.warnings))

    def test_autopilot_levels_beyond_suggest_still_only_suggest(self) -> None:
        res = build_plan(
            "实现 CSV 导出功能",
            secrets=RuntimeSecrets(autopilot_level="auto", router_enabled=True),
            pools=[],
            catalog=fallback_catalog(),
        )
        self.assertEqual(res.to_dict()["mode"], "suggest")
        self.assertFalse(res.to_dict()["executed"])
        self.assertTrue(any(("dispatch" in w) or ("只出计划" in w) or ("Phase B" in w) for w in res.warnings))

    def test_router_is_off_by_default(self) -> None:
        s = RuntimeSecrets()
        self.assertFalse(s.router_enabled)
        self.assertEqual(s.autopilot_level, "suggest")


class TestPlanUi(unittest.TestCase):
    def test_empty_state_and_form(self) -> None:
        html_out = render_plan_section(None, dict(STRINGS["zh"]), False)
        self.assertIn('id="planForm"', html_out)
        self.assertIn("自动编排预览", html_out)
        self.assertNotIn("planData", html_out)

    def test_plan_is_rendered_escaped_with_override_selects(self) -> None:
        res = build_plan(
            "实现 CSV 导出功能",
            secrets=RuntimeSecrets(),
            pools=[],
            catalog=fallback_catalog(),
        ).to_dict()
        res["goal"] = "<script>alert(1)</script>"
        res["assignments"][0]["why_zh"] = "<img src=x onerror=alert(1)>"
        out = render_plan_section(res, dict(STRINGS["zh"]), False)
        self.assertIn('class="plan-model"', out)
        self.assertIn('id="planData"', out)
        self.assertNotIn("<img src=x", out)
        self.assertNotIn("<script>alert(1)", out)
        self.assertIn("recalcPlan", out)
        en = render_plan_section(res, dict(STRINGS["en"]), True)
        self.assertIn("Plan only", en)


class TestCockpitPlanEndpoint(unittest.TestCase):
    def setUp(self):
        notifier = mock.patch("fleet_hub.notifier.send_notification", return_value=(True, "mocked"))
        notifier.start()
        self.addCleanup(notifier.stop)

    def _server(self, td: str):
        root = Path(td)
        db = FleetDB(root / "t.sqlite")
        ai_hub = root / "AI-Projects"
        ai_hub.mkdir()
        c = CockpitServer(db, ai_hub, port=0)
        port = c.server.server_address[1]
        t = threading.Thread(target=c.serve_forever, daemon=True)
        t.start()
        return c, port, t

    def _post(self, port: int, payload: dict, as_json: bool = True):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        if as_json:
            conn.request("POST", "/api/plan", body=json.dumps(payload), headers={"Content-Type": "application/json"})
        else:
            conn.request(
                "POST",
                "/api/plan",
                body=urllib.parse.urlencode(payload),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        r = conn.getresponse()
        body = r.read().decode("utf-8")
        conn.close()
        return r.status, r.getheader("Location"), body

    def test_post_plan_end_to_end(self) -> None:
        fake_snap = {"pools": [], "advisor": [], "bridges": [], "lens": None}
        with tempfile.TemporaryDirectory(prefix="plan-http-") as td:
            c, port, t = self._server(td)
            try:
                with mock.patch("fleet_hub.planner.load_paseo_catalog", return_value=fallback_catalog()), mock.patch(
                    "fleet_hub.telemetry.collect_cockpit_snapshot", return_value=fake_snap
                ):
                    # 1) CSRF is enforced.
                    status, _, body = self._post(port, {"goal": "x", "csrf": "wrong"})
                    self.assertEqual(status, 403)

                    # 2) Empty goal.
                    status, _, body = self._post(port, {"goal": "  ", "csrf": c.csrf_token})
                    self.assertEqual(status, 400)
                    self.assertEqual(json.loads(body)["error"], "empty_goal")

                    # 3) No plan yet.
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plan", timeout=5)
                    self.assertEqual(ctx.exception.code, 404)

                    # 4) Happy path.
                    status, _, body = self._post(
                        port, {"goal": "为登录接口增加 OAuth 鉴权并补单测", "csrf": c.csrf_token, "budget": "2.5"}
                    )
                    self.assertEqual(status, 200, body)
                    data = json.loads(body)
                    self.assertTrue(data["ok"])
                    self.assertFalse(data["executed"])
                    self.assertEqual(data["mode"], "suggest")
                    for key in ("dag", "assignments", "est_cost", "rationale"):
                        self.assertIn(key, data)
                    self.assertEqual(data["router_config"]["cost_cap_usd"], 2.5)
                    self.assertTrue(data["human_approval_required"])

                    # 5) Persisted + readable via GET and rendered in the cockpit page.
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plan", timeout=5) as resp:
                        got = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(got["ok"])
                    self.assertEqual(got["plan"]["goal"], data["goal"])
                    with mock.patch("fleet_hub.cockpit.collect_cockpit_snapshot", return_value=fake_snap):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as resp:
                            page = resp.read().decode("utf-8")
                    self.assertIn("planSection", page)
                    self.assertIn("自动编排预览", page)
                    self.assertIn("security_review", page)

                    # 6) Edited DAG + override round trip (the UI "re-estimate" path).
                    impl = next(a for a in data["assignments"] if a["node_id"] == "implement")
                    alt = impl["alternatives"][0]
                    status, _, body = self._post(
                        port,
                        {
                            "goal": data["goal"],
                            "graph": data["dag"],
                            "overrides": {"implement": f"{alt['provider']}/{alt['model']}"},
                            "csrf": c.csrf_token,
                        },
                    )
                    self.assertEqual(status, 200, body)
                    redo = json.loads(body)
                    picked = next(a for a in redo["assignments"] if a["node_id"] == "implement")
                    self.assertEqual((picked["provider"], picked["model"]), (alt["provider"], alt["model"]))

                    # 7) Cyclic DAG -> 400 with ok False.
                    cyc = {
                        "goal": "g",
                        "nodes": [
                            {"id": "a", "type": "implement", "depends_on": ["b"]},
                            {"id": "b", "type": "implement", "depends_on": ["a"]},
                        ],
                    }
                    status, _, body = self._post(port, {"graph": cyc, "csrf": c.csrf_token})
                    self.assertEqual(status, 400)
                    self.assertFalse(json.loads(body)["ok"])

                    # 8) Malformed inputs.
                    status, _, body = self._post(port, {"goal": "x", "budget": "abc", "csrf": c.csrf_token})
                    self.assertEqual(status, 400)
                    status, _, body = self._post(port, {"goal": "x", "overrides": "{not json", "csrf": c.csrf_token})
                    self.assertEqual(status, 400)
                    self.assertEqual(json.loads(body)["error"], "invalid_json")
                    status, _, body = self._post(port, {"goal": "x" * 4001, "csrf": c.csrf_token})
                    self.assertEqual(status, 400)

                    # 9) Form-encoded submit redirects back to the cockpit.
                    status, loc, _ = self._post(port, {"goal": "实现导出功能", "csrf": c.csrf_token}, as_json=False)
                    self.assertEqual(status, 303)
                    self.assertTrue((loc or "").startswith("/?ok=1&msg="), loc)
            finally:
                c.shutdown()
                t.join(timeout=2)

    def test_cross_origin_post_is_forbidden(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-http-") as td:
            c, port, t = self._server(td)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps({"goal": "x", "csrf": c.csrf_token}),
                    headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
                )
                r = conn.getresponse()
                r.read()
                conn.close()
                self.assertEqual(r.status, 403)
            finally:
                c.shutdown()
                t.join(timeout=2)


class TestPlanCli(unittest.TestCase):
    def tearDown(self) -> None:
        invalidate_catalog_cache()

    def run_cli(self, argv: list[str], td: str) -> tuple[int, str, str]:
        db = FleetDB(Path(td) / "cli.sqlite")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["pro", *argv]), mock.patch.object(
            cli, "FleetDB", return_value=db
        ), mock.patch.object(cli, "detect_ai_hub", return_value=Path(td)), mock.patch.object(
            cli, "load_secrets", return_value=RuntimeSecrets()
        ), mock.patch(
            "fleet_hub.planner.load_paseo_catalog", return_value=fallback_catalog()
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main()
        return rc, out.getvalue(), err.getvalue()

    def test_plan_json_output_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as td:
            rc, out, _ = self.run_cli(["plan", "实现 CSV 导出功能", "--offline", "--json", "--budget", "1.5"], td)
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertFalse(data["executed"])
            self.assertEqual(data["router_config"]["cost_cap_usd"], 1.5)
            self.assertEqual(load_last_plan(FleetDB(Path(td) / "cli.sqlite"))["goal"], data["goal"])

    def test_plan_text_output_and_no_save(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as td:
            rc, out, _ = self.run_cli(["plan", "修复登录报错 bug", "--offline", "--no-save"], td)
            self.assertEqual(rc, 0)
            self.assertIn("仅建议", out)
            self.assertIn("RealCost", out)
            self.assertIsNone(load_last_plan(FleetDB(Path(td) / "cli.sqlite")))

    def test_plan_override_and_graph_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as td:
            rc, out, _ = self.run_cli(["plan", "实现 CSV 导出功能", "--offline", "--json", "--no-save"], td)
            first = json.loads(out)
            impl = next(a for a in first["assignments"] if a["node_id"] == "implement")
            alt = impl["alternatives"][0]
            target = f"{alt['provider']}/{alt['model']}"
            graph_path = Path(td) / "dag.json"
            graph_path.write_text(json.dumps(first["dag"]), encoding="utf-8")
            rc, out, _ = self.run_cli(
                ["plan", "--graph", str(graph_path), "--override", f"implement={target}", "--offline", "--json", "--no-save"],
                td,
            )
            self.assertEqual(rc, 0)
            redo = json.loads(out)
            picked = next(a for a in redo["assignments"] if a["node_id"] == "implement")
            self.assertEqual(f"{picked['provider']}/{picked['model']}", target)

    def test_plan_rejects_bad_input(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plan-cli-") as td:
            rc, _, err = self.run_cli(["plan", "   "], td)
            self.assertEqual(rc, 2)
            rc, _, err = self.run_cli(["plan", "x", "--override", "no-equals"], td)
            self.assertEqual(rc, 2)
            cyc = Path(td) / "cyc.json"
            cyc.write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "a", "type": "implement", "depends_on": ["b"]},
                            {"id": "b", "type": "implement", "depends_on": ["a"]},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            rc, out, _ = self.run_cli(["plan", "--graph", str(cyc), "--offline", "--json", "--no-save"], td)
            self.assertEqual(rc, 1)
            self.assertFalse(json.loads(out)["ok"])


if __name__ == "__main__":
    unittest.main()


class TestRouterExcludeProvider(unittest.TestCase):
    def _catalog(self):
        from fleet_hub.agent_registry import PaseoCatalog
        return PaseoCatalog(
            providers=[
                {"provider": "claude", "status": "available", "label": "Claude Code"},
                {"provider": "antigravity", "status": "available", "label": "Antigravity"},
            ],
            models={
                "claude": [{"id": "claude-sonnet-5-5", "model": "Claude Sonnet 5.5"}],
                "antigravity": [{"id": "claude-sonnet-5-5", "model": "Claude Sonnet 5.5"}],
            },
            profiles=[],
            source="test",
        )

    def test_exclude_claude_provider_from_matrix(self):
        from fleet_hub.agent_registry import build_capability_matrix
        m = build_capability_matrix(self._catalog(), exclude_providers=["claude"])
        self.assertTrue(all(c.provider != "claude" for c in m.capabilities))
        self.assertTrue(any(c.provider == "antigravity" for c in m.capabilities))

    def test_without_exclusion_claude_present(self):
        from fleet_hub.agent_registry import build_capability_matrix
        m = build_capability_matrix(self._catalog())
        self.assertTrue(any(c.provider == "claude" for c in m.capabilities))
