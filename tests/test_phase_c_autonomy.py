"""Phase C persistence, calibration, and scheduling with offline fakes."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from fleet_hub.agent_registry import Capability, CapabilityMatrix, Price, load_paseo_catalog
from fleet_hub.config import RuntimeSecrets
from fleet_hub.db import FleetDB
from fleet_hub.planner import _load_feedback
from fleet_hub.router import route_plan
from fleet_hub.scheduler import add_schedule, list_schedules, run_schedule
from fleet_hub.taskgraph import TaskGraph, TaskNode
from fleet_hub.value_ledger import monthly_report, record_attempt, render_markdown
from fleet_hub.verifier import VerifyResult


class TestPhaseC(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name)
        self.db = FleetDB(self.path / "fleet.sqlite")
        self.node = {
            "assignment": {"node_id": "n1", "type": "implement", "value_usd": 10},
            "tiers": [{"provider": "codex", "model": "a", "real_cost_usd": 1}],
            "tier": 0,
            "attempts": [],
            "launched_at": "2026-11-01T01:00:00+0000",
        }

    def record(self, run_id, passed=True, actual_cost=2):
        run = {"run_id": run_id}
        record_attempt(self.db, run, self.node)
        record_attempt(self.db, run, self.node, passed=passed, actual_cost=actual_cost,
                       finished_at="2026-11-01T01:05:00+0000")

    def test_monthly_roi_idempotent_and_unknown_cost(self):
        self.record("one")
        self.record("one")
        self.node["attempts"] = [{}]
        self.record("one", passed=False, actual_cost=2)
        report = monthly_report(FleetDB(self.db.db_path), "2026-11")
        self.assertEqual(report["attempts"], 2)
        self.assertEqual(report["verified_outputs"], 1)
        self.assertEqual(report["estimated_cost_usd"], 2)
        self.assertEqual(report["roi"], 1.5)
        self.assertIn("150.0%", render_markdown(report))
        self.record("unknown", actual_cost=None)
        self.assertIsNone(monthly_report(self.db, "2026-11")["roi"])
        self.assertEqual(monthly_report(self.db, "2026-12")["attempts"], 0)

    def test_persisted_feedback_changes_route(self):
        graph = TaskGraph(goal="Implement", nodes=[TaskNode(id="n1", title="Implement", type="implement")])
        caps = [
            Capability("codex", model, "codex", model, {"implement": fit}, 0.8, 0.8, 1000000,
                       Price(1, 0.1, 1), "external", True)
            for model, fit in [("a", 0.82), ("b", 0.80)]
        ]
        matrix = CapabilityMatrix(caps)
        self.assertEqual(route_plan(graph, matrix)["assignments"][0]["model"], "a")
        self.record("failure", passed=False, actual_cost=3)
        matrix.feedback = _load_feedback(FleetDB(self.db.db_path))
        self.assertLess(matrix.feedback[("implement", "a", "codex")], 0)
        self.assertEqual(route_plan(graph, matrix)["assignments"][0]["model"], "b")

    @patch("fleet_hub.scheduler.build_plan")
    def test_schedule_preview_and_real_gate(self, plan):
        add_schedule(self.db, "nightly", "implement docs", repo=self.path, window="22-06")
        self.assertEqual(list_schedules(self.db)[0]["name"], "nightly")
        plan.return_value.to_dict.return_value = {
            "goal": "implement docs", "assignments": [
                {"node_id": "n1", "provider": "codex", "model": "gpt", "type": "implement"}
            ]
        }
        client = Mock()
        options = dict(secrets=RuntimeSecrets(), ai_hub=self.path, offline=True, client=client,
                       now=datetime(2026, 11, 1, 23, tzinfo=timezone.utc))
        preview = run_schedule(self.db, "nightly", **options)
        self.assertTrue(preview["dry_run"])
        self.assertFalse(preview["executed"])
        self.assertEqual(len(preview["calls"]), 1)
        self.assertFalse(preview["schedule_blockers"])
        blocked = run_schedule(self.db, "nightly", dry_run=False, **options)
        self.assertFalse(blocked["ok"])
        client.create.assert_not_called()

    @patch("fleet_hub.telemetry.collect_cockpit_snapshot")
    @patch("fleet_hub.scheduler.build_plan")
    def test_quota_protection_and_active_schedule_limit(self, plan, telemetry):
        for name in ("one", "two"):
            add_schedule(self.db, name, "implement docs", repo=self.path, window="00-00")
        plan.return_value.to_dict.return_value = {
            "goal": "implement docs", "router_config": {"cost_cap_usd": 1},
            "assignments": [{"node_id": "n1", "provider": "antigravity",
                             "model": "claude-sonnet", "type": "implement",
                             "pool": "agy_claude_5h", "real_cost_usd": 0.1}],
        }
        client = Mock()
        client.create.return_value = {"id": "agent-1", "cwd": ""}
        options = dict(
            secrets=RuntimeSecrets(router_enabled=True, autopilot_level="assisted", executor_dry_run=False,
                                   sandbox_image="python:3.11", sandbox_paseo_host="sandbox:6779"),
            ai_hub=self.path, dry_run=False, client=client,
        )
        telemetry.return_value = {"pools": [{"pool": "agy_claude_5h", "pct": 10}]}
        self.assertFalse(run_schedule(self.db, "one", **options)["ok"])
        client.create.assert_not_called()
        telemetry.return_value = {"pools": [{"pool": "agy_claude_5h", "pct": 80}]}
        with patch("fleet_hub.worktree.install_redzone_pre_push_hook"):
            result = run_schedule(self.db, "one", **options)
        self.assertTrue(result["executed"])
        self.assertFalse(run_schedule(self.db, "two", **options)["ok"])
        client.create.assert_called_once()
        client.status.return_value = {"status": "idle", "actual_cost_usd": 0.15}
        with patch("fleet_hub.executor.verify_worktree", return_value=VerifyResult(True, "passed")):
            finished = run_schedule(self.db, "one", **options)
        self.assertEqual(finished["status"], "done")
        with self.db._connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM quota_snapshots").fetchone()[0], 4)
            row = conn.execute("SELECT passed, actual_cost_usd FROM value_ledger").fetchone()
            self.assertEqual(tuple(row), (1, 0.15))

    def test_paseo_trigger_uses_dry_run(self):
        client = Mock()
        add_schedule(self.db, "nightly", "review", repo=self.path,
                     cron="0 3 * * *", trigger="heartbeat", client=client)
        argv = client._exec.call_args.args[0]
        self.assertEqual(argv[:2], ["heartbeat", "create"])
        self.assertIn("schedule run nightly", argv[-1])
        self.assertNotIn("--run", argv[-1])

    def test_multiple_paseo_hosts_and_explicit_remote_catalog(self):
        runner = Mock(side_effect=[
            [{"serverId": "one", "label": "build", "source": {"key": "private"}},
             {"serverId": "two", "label": "review"}],
            [{"provider": "codex", "enabled": "Enabled", "status": "available"}],
            [{"id": "gpt"}],
        ])
        catalog = load_paseo_catalog(RuntimeSecrets(), runner=runner, host="ssh://builder")
        self.assertEqual(catalog.hosts, [{"serverId": "one", "label": "build"},
                                         {"serverId": "two", "label": "review"}])
        self.assertEqual(catalog.models["codex"][0]["id"], "gpt")
        self.assertTrue(all(call.args[0][-2:] == ["--host", "ssh://builder"]
                            for call in runner.call_args_list))
