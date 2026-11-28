"""Phase B unit tests: executor dry-run/gates/kill + verifier scope/classify.

Deterministic and offline: no real Paseo agent is ever created and no subprocess
network calls are made.
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fleet_hub import executor as ex
from fleet_hub import verifier as vf
from fleet_hub.config import RuntimeSecrets
from fleet_hub.db import FleetDB


def _assign(**over):
    a = {
        "node_id": "W2",
        "type": "implement",
        "difficulty": 3,
        "title": "impl OAuth",
        "provider": "antigravity",
        "model": "claude-sonnet-5-5",
        "harness": "antigravity",
        "pool": "agy_claude_5h",
        "real_cost_usd": 0.10,
        "feasible": True,
        "mode": "default",
        "depends_on": [],
        "allowed_files": ["fleet_hub/auth.py"],
        "acceptance": ["python -m unittest discover -s tests"],
    }
    a.update(over)
    return a


class TestExecutorDryRun(unittest.TestCase):
    def _plan(self):
        return {
            "ok": True,
            "goal": "add OAuth with tests",
            "project": "quotapilot",
            "assignments": [_assign()],
            "waves": [["W2"]],
            "router_config": {"cost_cap_usd": 3.0, "per_task_cap_usd": 0.5},
        }

    def test_build_call_shape(self):
        c = ex.build_call("goal", _assign(), run_id="run-abcdef123456", repo="/tmp/repo")
        self.assertEqual(c.provider, "antigravity")
        self.assertEqual(c.model, "claude-sonnet-5-5")
        self.assertTrue(c.branch.startswith("bot/"))
        self.assertIn("paseo", c.argv)
        self.assertIn("--no-wait", c.argv)
        tools = [m["tool"] for m in c.mcp]
        self.assertIn("create_agent", tools)
        self.assertTrue(c.to_dict()["notifyOnFinish"])
        # never auto-grant bypass/yolo permissions
        self.assertNotIn("bypass", " ".join(c.argv).lower())

    def test_dispatch_dry_run_creates_no_agent(self):
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "t.sqlite")
            res = ex.dispatch(self._plan(), db=db, secrets=RuntimeSecrets(), dry_run=True, repo_path=td)
            self.assertTrue(res["dry_run"])
            self.assertFalse(res["executed"])
            self.assertEqual(len(res["calls"]), 1)
            self.assertIn("干跑", res["message"])
            # nothing persisted as a running agent
            self.assertEqual(ex.list_runs(db), [])

    def test_cost_gate_blocks_over_cap(self):
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "t.sqlite")
            plan = self._plan()
            plan["router_config"] = {"cost_cap_usd": 0.01, "per_task_cap_usd": 0.01}
            res = ex.dispatch(plan, db=db, secrets=RuntimeSecrets(), dry_run=True, repo_path=td)
            self.assertTrue(res["cost_problems"])

    def test_guard_blocks_claude_tunnel(self):
        probs = ex.guard_assignment(
            _assign(provider="claude", model="claude-sonnet-5-5", feasible=True), RuntimeSecrets()
        )
        joined = " ".join(probs).lower()
        self.assertTrue("claude" in joined or "排除" in " ".join(probs))

    def test_real_run_blocked_by_default(self):
        blockers = ex.real_run_blockers(RuntimeSecrets())
        joined = " ".join(blockers)
        self.assertIn("FLEET_ROUTER_ENABLED", joined)
        self.assertIn("EXECUTOR_DRY_RUN", joined)
        self.assertIn("FLEET_SANDBOX_IMAGE", joined)
        self.assertIn("FLEET_SANDBOX_PASEO_HOST", joined)

    def test_cross_process_run_claim_is_exclusive_and_expires(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "claim.sqlite")
            self.assertTrue(ex._claim_run(db, "run-1", "owner-a"))
            self.assertFalse(ex._claim_run(db, "run-1", "owner-b"))
            self.assertTrue(ex._claim_run(db, "run-1", "owner-a"))
            ex._release_claim(db, "run-1", "owner-a")
            self.assertTrue(ex._claim_run(db, "run-1", "owner-b"))
            ex._release_claim(db, "run-1", "owner-b")
            db.set_meta("exec_claim:run-1", json.dumps({"owner": "stale", "ts": time.time() - 120}))
            self.assertTrue(ex._claim_run(db, "run-1", "owner-c"))

    def test_paseo_client_targets_configured_sandbox_host(self) -> None:
        with mock.patch("fleet_hub.executor.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "{}"
            run.return_value.stderr = ""
            client = ex.PaseoClient(binary=Path("/bin/paseo"), host="sandbox:6779")
            client._exec(["status"])
            cmd = run.call_args.args[0]
            self.assertIn("--host=sandbox:6779", cmd)
            self.assertIn("status", cmd)

    def test_budget_reservation_is_atomic_and_records_actual(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "budget.sqlite")
            ok, msg = ex.reserve_budget(db, "r1", 2.0, 3.0)
            self.assertTrue(ok, msg)
            ok, msg = ex.reserve_budget(db, "r2", 1.5, 3.0)
            self.assertFalse(ok)
            self.assertIn("超出", msg)
            ok, msg = ex.reserve_budget(db, "r1", 2.5, 3.0)
            self.assertTrue(ok, msg)
            ex.record_budget_actual(db, "r1", 1.2)
            data = json.loads(db.get_meta("exec_budget:r1"))
            self.assertEqual(data["actual"], 1.2)
            self.assertTrue(data["closed"])
            ex.release_budget(db, "r1")
            self.assertEqual(db.get_meta("exec_budget:r1"), "")

    def test_kill_reconciles_all_runs_and_keeps_unconfirmed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "kill.sqlite")
            for i in range(55):
                run = {
                    "run_id": f"r{i:03d}", "status": "running", "goal": "g", "project": "p",
                    "repo_path": td, "created_at": "now", "caps": {}, "spent_real_usd": 0.0,
                    "agents_launched": 1,
                    "nodes": {"n": {"state": "running", "agent_id": f"a{i:03d}", "task_id": "t"}},
                }
                ex.save_run(db, run)

            class Client:
                def __init__(self) -> None:
                    self.stopped: list[str] = []

                def stop(self, agent_id: str, delete: bool = False) -> None:
                    if agent_id == "a054":
                        raise ex.ExecutorError("stop failed")
                    self.stopped.append(agent_id)

            client = Client()
            result = ex.engage_kill(db, client=client)
            self.assertFalse(result["ok"])
            self.assertEqual(len(client.stopped), 54)
            self.assertEqual(result["unconfirmed_agents"], ["a054"])
            first = ex.get_run(db, "r000")
            last = ex.get_run(db, "r054")
            assert first and last
            self.assertEqual(first["status"], "killed")
            self.assertEqual(last["status"], "killed_pending_stop")
            self.assertEqual(last["nodes"]["n"]["state"], "stop_unconfirmed")

    def test_kill_switch_blocks_and_releases(self):
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "t.sqlite")
            self.assertFalse(ex.kill_engaged(db))
            ex.engage_kill(db, client=object())  # dummy client; no running agents
            self.assertTrue(ex.kill_engaged(db))
            self.assertIn("kill", " ".join(ex.real_run_blockers(RuntimeSecrets(), db)).lower())
            ex.release_kill(db)
            self.assertFalse(ex.kill_engaged(db))


class TestVerifier(unittest.TestCase):
    def test_classify_safe_vs_unsafe(self):
        self.assertEqual(
            vf.classify_acceptance("python -m unittest discover -s tests"),
            ["python", "-m", "unittest", "discover", "-s", "tests"],
        )
        self.assertIsNone(vf.classify_acceptance("echo hi; rm -rf /"))
        self.assertIsNone(vf.classify_acceptance("运行测试"))

    def test_check_scope(self):
        self.assertEqual(vf.check_scope(["fleet_hub/a.py"], ["fleet_hub/*"], False), [])
        self.assertTrue(vf.check_scope(["secret.py"], ["fleet_hub/*"], False))
        self.assertTrue(vf.check_scope(["x.py"], [], True))  # read-only task modified files


if __name__ == "__main__":
    unittest.main()
