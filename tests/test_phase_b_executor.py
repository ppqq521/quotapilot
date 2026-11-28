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
from fleet_hub.config import RuntimeSecrets, scrub_env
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

    def test_advance_run_builds_sandbox_runner_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "advance.sqlite")
            run = {"run_id": "r1", "status": "running", "goal": "g", "project": "p", "repo_path": td,
                   "created_at": "now", "caps": {}, "spent_real_usd": 0.0, "agents_launched": 0, "nodes": {}}
            ex.save_run(db, run)
            secrets = RuntimeSecrets(sandbox_required=True, sandbox_image="python:3.11", sandbox_paseo_host="sandbox:6779")
            with mock.patch("fleet_hub.executor.make_sandbox_runner", return_value=mock.Mock()) as make_runner:
                ex.advance_run(db, "r1", secrets=secrets, client=mock.Mock())
            make_runner.assert_called_once()

    def test_map_worktree_path_for_remote_container(self):
        secrets = RuntimeSecrets(sandbox_worktree_container_root="/home/paseo", sandbox_worktree_host_root="/host/home")
        self.assertEqual(
            ex._map_worktree_path("/home/paseo/.paseo/worktrees/x", secrets),
            "/host/home/.paseo/worktrees/x",
        )
        self.assertEqual(ex._map_worktree_path("/tmp/local", secrets), "/tmp/local")

    def test_build_call_pi_provider_omits_mode(self):
        assign = _assign(provider="pi", model="magpie/opencode-go/hy4-flash-free", mode="auto")
        c = ex.build_call("goal", assign, run_id="run-abcdef123456", repo="/tmp/repo")
        self.assertEqual(c.mode, "")
        self.assertNotIn("--mode", c.argv)
        self.assertIn("pi/magpie/opencode-go/hy4-flash-free", c.argv)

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

    def test_paseo_client_json_status_and_errors(self) -> None:
        self.assertEqual(ex.PaseoClient._json('no json'), {})
        self.assertEqual(ex.PaseoClient._json('[{"id": "a"}]'), {"id": "a"})
        self.assertEqual(ex.PaseoClient._json('{"id": "a"}'), {"id": "a"})
        self.assertEqual(ex._dig({"a": {"b": {"cwd": "/x"}}}, ("cwd",)), "/x")
        self.assertEqual(ex._dig("no", ("cwd",)), "")

        client = ex.PaseoClient(binary=Path("/bin/paseo"))
        client._exec = mock.Mock(return_value='{"status": "idle", "cwd": "/wt", "actualCostUsd": 0.2}')
        st = client.status("a1")
        self.assertEqual(st["status"], "idle")
        self.assertEqual(st["actual_cost_usd"], 0.2)

        client._exec = mock.Mock(return_value='{"Id": "a1", "Status": "idle", "Cwd": "/wt", "LastUsage": {"CostUsd": 0.3}}')
        upper = client.status("a1")
        self.assertEqual(upper["status"], "idle")
        self.assertEqual(upper["cwd"], "/wt")
        self.assertEqual(upper["actual_cost_usd"], 0.3)

        client._exec = mock.Mock(return_value='{"id": "agent-1", "cwd": "/wt"}')
        call = ex.PaseoCall(node_id="n1", provider="codex", model="m", title="t", prompt="p",
                            cwd="/wt", slug="s", branch="b", base="HEAD")
        created = client.create(call)
        self.assertEqual(created["id"], "agent-1")

        client._exec = mock.Mock(return_value="")
        client.stop("a1")
        client.stop("a1", delete=True)
        self.assertEqual(client._exec.call_count, 2)

        with self.assertRaises(ex.ExecutorError):
            missing = ex.PaseoClient(binary=Path("/bin/paseo"))
            missing.binary = None
            missing._exec(["status"])

    @mock.patch("fleet_hub.executor.subprocess.run")
    def test_paseo_client_exec_failure_maps_to_executor_error(self, run) -> None:
        run.return_value.returncode = 2
        run.return_value.stdout = ""
        run.return_value.stderr = "bad"
        with self.assertRaises(ex.ExecutorError):
            ex.PaseoClient(binary=Path("/bin/paseo"))._exec(["status"])
        run.side_effect = OSError("missing")
        with self.assertRaises(ex.ExecutorError):
            ex.PaseoClient(binary=Path("/bin/paseo"))._exec(["status"])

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
            self.assertEqual(data["reserved"], 0.0)
            self.assertTrue(data["closed"])
            # Closed reservations must not block later runs.
            ok, msg = ex.reserve_budget(db, "r3", 2.0, 3.0)
            self.assertTrue(ok, msg)
            ex.release_budget(db, "r1")
            self.assertEqual(db.get_meta("exec_budget:r1"), "")

    def test_scrub_env_removes_common_cloud_and_bot_tokens(self) -> None:
        cleaned = scrub_env({
            "PATH": "/bin", "HOME": "/tmp", "GITHUB_TOKEN": "x", "HF_TOKEN": "x",
            "AWS_SECRET_ACCESS_KEY": "x", "FLEET_NOTIFY_URLS": "tgram://x",
            "OPENAI_API_KEY": "x", "SSH_AUTH_SOCK": "/tmp/sock", "PGPASSFILE": "/private/pass", "KEEP_ME": "ok",
        }, keep=("KEEP_ME",))
        self.assertEqual(cleaned, {"PATH": "/bin", "HOME": "/tmp", "KEEP_ME": "ok"})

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

            class RetryClient:
                def __init__(self) -> None:
                    self.stopped: list[str] = []

                def stop(self, agent_id: str, delete: bool = False) -> None:
                    self.stopped.append(agent_id)

            retry = RetryClient()
            result2 = ex.engage_kill(db, client=retry)
            self.assertTrue(result2["ok"], result2)
            self.assertEqual(retry.stopped, ["a054"])
            final = ex.get_run(db, "r054")
            assert final
            self.assertEqual(final["status"], "killed")
            self.assertEqual(final["nodes"]["n"]["state"], "killed")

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

    def test_verify_empty_worktree_fails_closed(self):
        result = vf.verify_worktree("", ["python -m unittest"], read_only=False)
        self.assertFalse(result.passed)
        self.assertIn("worktree not found", result.reason)

    def test_check_scope(self):
        self.assertEqual(vf.check_scope(["fleet_hub/a.py"], ["fleet_hub/*"], False), [])
        self.assertTrue(vf.check_scope(["secret.py"], ["fleet_hub/*"], False))
        self.assertTrue(vf.check_scope(["x.py"], [], False))  # no allowlist is fail-closed
        self.assertTrue(vf.check_scope(["x.py"], [], True))  # read-only task modified files

    def test_verify_fails_closed_when_git_status_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            result = vf.verify_worktree(td, ["python -c 'import sys; sys.exit(0)'"], allowed_files=["x.py"])
        self.assertFalse(result.passed)
        self.assertIn("changed-files check failed", result.reason)

    def test_manual_acceptance_requires_human_review(self):
        with tempfile.TemporaryDirectory() as td:
            result = vf.verify_worktree(
                td, ["请人工检查 UI"], allowed_files=["x.py"],
                changed_files_fn=lambda _p, _s: [],
            )
        self.assertFalse(result.passed)
        self.assertIn("manual", result.reason.lower())

    def test_path_allowed_patterns_and_signature(self):
        self.assertTrue(vf.path_allowed("fleet_hub/a.py", ["fleet_hub/*"]))
        self.assertTrue(vf.path_allowed("fleet_hub/sub/a.py", ["fleet_hub/"]))
        self.assertTrue(vf.path_allowed("fleet_hub/sub/a.py", ["fleet_hub/**"]))
        self.assertTrue(vf.path_allowed("a.py", ["*.py"]))
        self.assertFalse(vf.path_allowed("other/a.py", ["fleet_hub/*"]))
        self.assertEqual(vf.failure_signature([], []), "")
        a = vf.CommandResult("python -m unittest", 1, False, output_tail="error 123")
        b = vf.CommandResult("python -m unittest", 1, False, output_tail="error 456")
        self.assertEqual(vf.failure_signature([a], []), vf.failure_signature([b], []))

    def test_detect_default_commands(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            py = root / "py"
            (py / "tests").mkdir(parents=True)
            (py / "tests" / "test_x.py").write_text("", encoding="utf-8")
            self.assertEqual(vf.detect_default_commands(py)[0][:2], ["python", "-m"])
            npm = root / "npm"
            npm.mkdir()
            (npm / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
            self.assertEqual(vf.detect_default_commands(npm)[0], ["npm", "test", "--silent"])
            make = root / "make"
            make.mkdir()
            (make / "Makefile").write_text("test:\n\tpython -m unittest\n", encoding="utf-8")
            self.assertEqual(vf.detect_default_commands(make)[0], ["make", "test"])

    def test_verify_worktree_outcomes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = vf.verify_worktree(root / "missing")
            self.assertFalse(missing.passed)

            self.assertFalse(vf.verify_worktree(root, []).passed)

            read_only = vf.verify_worktree(root, [], read_only=True, changed_files_fn=lambda _p, _s: [])
            self.assertTrue(read_only.passed)

            def runner_ok(argv, cwd, env, timeout):
                return 0, "ok"

            passed = vf.verify_worktree(
                root, ["python -m unittest"], runner=runner_ok,
                changed_files_fn=lambda _p, _s: ["fleet_hub/a.py"], allowed_files=["fleet_hub/*"],
            )
            self.assertTrue(passed.passed)
            self.assertEqual(len(passed.commands), 1)

            def runner_fail(argv, cwd, env, timeout):
                return 2, "boom"

            failed = vf.verify_worktree(
                root, ["python -m unittest"], runner=runner_fail,
                changed_files_fn=lambda _p, _s: ["fleet_hub/a.py"], allowed_files=["fleet_hub/*"],
            )
            self.assertFalse(failed.passed)
            self.assertIn("failed", failed.reason)
            self.assertTrue(failed.signature)

            scope = vf.verify_worktree(
                root, ["python -m unittest"], runner=runner_ok,
                changed_files_fn=lambda _p, _s: ["secret.py"], allowed_files=["fleet_hub/*"],
            )
            self.assertFalse(scope.passed)
            self.assertIn("scope", scope.reason)

    def test_default_runner_handles_timeout_and_oserror(self):
        with mock.patch("fleet_hub.verifier.subprocess.run", side_effect=vf.subprocess.TimeoutExpired(["python"], 1)):
            code, out = vf._default_runner(["python", "-V"], Path("."), {}, 1)
            self.assertEqual(code, 124)
            self.assertIn("timeout", out)
        with mock.patch("fleet_hub.verifier.subprocess.run", side_effect=OSError("boom")):
            code, out = vf._default_runner(["python", "-V"], Path("."), {}, 1)
            self.assertEqual(code, 127)
            self.assertIn("cannot execute", out)


if __name__ == "__main__":
    unittest.main()
