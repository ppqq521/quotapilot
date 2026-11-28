"""Phase D coverage with temporary storage and no external execution."""

import io
import json
import tempfile
import threading
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
import urllib.error
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from fleet_hub import executor
from fleet_hub.agent_registry import Capability, CapabilityMatrix, PaseoCatalog, Price, build_capability_matrix, load_paseo_catalog
from fleet_hub.cli import cmd_value
from fleet_hub.cockpit import CockpitServer
from fleet_hub.config import RuntimeSecrets
from fleet_hub.db import FleetDB
from fleet_hub.notifier import notify_event
from fleet_hub.planner import build_plan, persist_plan
from fleet_hub.sandbox import execute_sandbox, make_sandbox_runner, preview_sandbox
from fleet_hub.sandbox_verify import verify_sandbox_environment
from fleet_hub.service_manager import _daemon_command
from fleet_hub.taskgraph import TaskGraph, TaskNode


class TestNotifier(unittest.TestCase):
    @patch("fleet_hub.notifier._proxy_env", return_value={})
    @patch("fleet_hub.notifier.subprocess.run")
    @patch("fleet_hub.notifier.resolve_tool_bin", return_value=Path("/bin/apprise"))
    def test_event_uses_apprise(self, resolve_tool, run, _proxy):
        run.return_value.returncode = 0
        self.assertFalse(notify_event(RuntimeSecrets(), "PLAN_READY", "silent"))
        run.assert_not_called()
        self.assertTrue(notify_event(RuntimeSecrets(fleet_notify_urls="test://example.org"),
                                     "PLAN_READY", "ready"))
        resolve_tool.assert_called_once_with("apprise")
        argv = run.call_args.args[0]
        self.assertIn("apprise", Path(argv[argv.index("-t") - 1]).name)
        self.assertIn("PLAN_READY", argv[argv.index("-t") + 1])
        self.assertEqual(argv[-3:], ["-b", "ready", "test://example.org"])


class TestSandbox(unittest.TestCase):
    def test_preview_does_not_expose_credentials_or_enable_network(self):
        preview = preview_sandbox(
            "python:3.11", ["python", "-V"], allowed_domains=["API.Example.org."],
            destinations={"api.example.org": ["8.8.8.8"]},
            mcp=["tool@digest"], allowed_mcp=["tool@digest"],
            plugins=["plugin@digest"], allowed_plugins=["plugin@digest"],
            env={"OPENAI_API_KEY": "secret", "mixed_api_key": "other", "PATH": "/bin"},
        )
        self.assertTrue(preview.ok)
        self.assertTrue(preview.network_allowed)
        self.assertEqual(preview.allowed_domains, ("api.example.org",))
        self.assertEqual(preview.removed_env_keys, ("OPENAI_API_KEY", "mixed_api_key"))
        self.assertEqual(preview.argv[:2], ("docker", "run"))
        self.assertEqual(preview.argv[-3:], ("python:3.11", "python", "-V"))
        self.assertIn("--network=none", preview.argv)
        self.assertIn("--cap-drop=ALL", preview.argv)
        self.assertNotIn("secret", repr(preview))

    def test_deny_by_default_and_block_metadata_even_with_allowlist(self):
        for destinations in (
            {"other.example.org": ["8.8.8.8"]},
            {"api.example.org": ["8.8.8.8", "169.254.169.254"]},
            {"api.example.org": ["::ffff:169.254.2.1"]},
            {"api.example.org": ["127.0.0.1"]},
            {"api.example.org": []},
        ):
            with self.subTest(destinations=destinations):
                preview = preview_sandbox("image", ["true"], allowed_domains=["api.example.org"],
                                          destinations=destinations, env={})
                self.assertFalse(preview.network_allowed)
                self.assertFalse(preview.ok)
                self.assertEqual(preview.blocked_networks, ("169.254.0.0/16",))
        preview = preview_sandbox("image", ["true"], allowed_domains=["*.example.org"],
                                  mcp=["extra"], plugins=["extra"], env={})
        self.assertEqual(preview.network_default, "deny")
        self.assertFalse(preview_sandbox("image", ["true"], env={}).network_allowed)
        self.assertEqual(len(preview.violations), 3)
        with self.assertRaises(ValueError):
            preview_sandbox("image", ["true"], dry_run=False)
        for backend in ("e2b", "microvm"):
            with self.assertRaises(NotImplementedError):
                preview_sandbox("image", ["true"], backend=backend)

    def test_execute_dry_run_never_invokes_runner(self) -> None:
        calls: list[object] = []

        def runner(argv, child_env, timeout):
            calls.append(argv)
            return CompletedProcess(argv, 0, "should-not-run", "")

        result = execute_sandbox("image", ["true"], env={}, dry_run=True, runner=runner)
        self.assertTrue(result.ok)
        self.assertFalse(result.executed)
        self.assertEqual(calls, [])
        self.assertIn("--network=none", result.argv)

    def test_execute_rejects_policy_violations_before_running(self) -> None:
        def runner(argv, child_env, timeout):
            self.fail("runner must not be called for invalid policy")

        result = execute_sandbox("image", ["true"], mcp=["extra"], env={}, dry_run=False, runner=runner)
        self.assertFalse(result.ok)
        self.assertFalse(result.executed)
        self.assertTrue(any("MCP is not allowlisted" in v for v in result.violations))

    def test_execute_rejects_network_egress_until_controlled_backend_exists(self) -> None:
        def runner(argv, child_env, timeout):
            self.fail("runner must not be called when egress backend is unavailable")

        result = execute_sandbox(
            "image",
            ["true"],
            allowed_domains=["api.example.org"],
            destinations={"api.example.org": ["8.8.8.8"]},
            env={},
            dry_run=False,
            runner=runner,
        )
        self.assertFalse(result.ok)
        self.assertFalse(result.executed)
        self.assertTrue(any("controlled egress" in v for v in result.violations))

    def test_execute_scrubs_env_and_uses_injected_runner(self) -> None:
        captured: dict[str, object] = {}

        def runner(argv, child_env, timeout):
            captured["argv"] = argv
            captured["env"] = child_env
            captured["timeout"] = timeout
            return CompletedProcess(argv, 0, "ok", "")

        result = execute_sandbox(
            "image",
            ["true"],
            env={"OPENAI_API_KEY": "secret", "PATH": "/bin"},
            dry_run=False,
            runner=runner,
            timeout=7.5,
        )
        self.assertTrue(result.ok)
        self.assertTrue(result.executed)
        self.assertEqual(result.stdout, "ok")
        child_env = captured["env"]
        assert isinstance(child_env, dict)
        self.assertNotIn("OPENAI_API_KEY", child_env)
        self.assertEqual(child_env.get("PATH"), "/bin")
        self.assertEqual(captured["timeout"], 7.5)

    def test_make_sandbox_runner_mounts_cwd_and_scrubs_env(self) -> None:
        captured: dict[str, object] = {}

        def runner(argv, child_env, timeout):
            captured["argv"] = argv
            captured["env"] = child_env
            return CompletedProcess(argv, 0, "passed", "")

        with tempfile.TemporaryDirectory() as td:
            sandbox_runner = make_sandbox_runner("python:3.11", runner=runner)
            code, output = sandbox_runner(["python", "-V"], td, {"OPENAI_API_KEY": "secret", "PATH": "/bin"}, 5)

        self.assertEqual(code, 0)
        self.assertEqual(output, "passed")
        argv = captured["argv"]
        assert isinstance(argv, tuple)
        self.assertIn("-v", argv)
        self.assertIn("-w", argv)
        self.assertIn("/workspace", argv)
        child_env = captured["env"]
        assert isinstance(child_env, dict)
        self.assertNotIn("OPENAI_API_KEY", child_env)


class TestProduction(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name)
        self.db = FleetDB(self.path / "test.sqlite")
        self.secrets = RuntimeSecrets(
            router_enabled=True, autopilot_level="assisted", executor_dry_run=False,
            sandbox_image="python:3.11", sandbox_paseo_host="sandbox:6779",
            fleet_notify_urls="test://example.org",
        )

    @patch("fleet_hub.notifier.send_notification", return_value=(True, "sent"))
    def test_notifications_and_verifier_feedback_through_execution(self, send):
        graph = TaskGraph(goal="Implement feature", nodes=[
            TaskNode(id="n1", title="Implement feature", type="implement",
                     acceptance=["python -m unittest"], allowed_files=["app.py"]),
        ])
        matrix = CapabilityMatrix([
            Capability("codex", model, "codex", model, {"implement": fit}, 0.8, 0.8, 1000000,
                       Price(1, 0.1, 1), "external", True)
            for model, fit in [("a", 0.82), ("b", 0.80)]
        ])

        def plan(db):
            return build_plan(graph.goal, db=db, secrets=self.secrets, pools=[],
                              catalog=PaseoCatalog(), matrix=matrix, graph_override=graph.to_dict(),
                              cost_cap_usd=1)

        first = plan(self.db)
        self.assertEqual(first.assignments[0]["model"], "a")
        persist_plan(self.db, first, secrets=self.secrets)
        fake_client = Mock()
        fake_client.create.return_value = {"id": "agent-1", "cwd": str(self.path)}
        fake_client.status.return_value = {"status": "idle", "actual_cost_usd": 0.1}
        runner = Mock(return_value=(1, "test failed"))
        with patch("fleet_hub.worktree.install_redzone_pre_push_hook"):
            preview = executor.dispatch(first.to_dict(), db=self.db, secrets=self.secrets,
                                        repo_path=self.path, client=fake_client)
            self.assertFalse(preview["executed"])
            fake_client.create.assert_not_called()
            result = executor.dispatch(first.to_dict(), db=self.db, secrets=self.secrets,
                                       repo_path=self.path, client=fake_client, dry_run=False)
        self.assertTrue(result["executed"], result)
        run_id = result["run"]["run_id"]
        for _ in range(2):
            run = executor.advance_run(self.db, run_id, client=fake_client,
                                       secrets=self.secrets, verify_runner=runner)
            self.assertEqual(run["status"], "failed")
        runner.assert_called_once()
        reopened = FleetDB(self.db.db_path)
        with reopened._connect() as conn:
            row = conn.execute("SELECT task_type, model, harness, passed, actual_cost_usd FROM routing_feedback").fetchone()
        self.assertEqual(tuple(row), ("implement", "a", "codex", 0, 0.1))
        self.assertEqual(plan(reopened).assignments[0]["model"], "b")
        with patch("fleet_hub.cli.FleetDB", return_value=reopened), \
             patch("fleet_hub.cli.load_secrets", return_value=self.secrets), redirect_stdout(io.StringIO()):
            self.assertEqual(cmd_value(Namespace(month=None, json=True)), 0)
        self.assertFalse(notify_event(RuntimeSecrets(), "ROI_REPORT", "silent"))
        self.assertEqual([call.args[1].split("[")[-1][:-1] for call in send.call_args_list],
                         ["PLAN_READY", "ROUTE_ASSIGNED", "VERIFY_FAILED", "ROI_REPORT"])

    @patch("fleet_hub.cockpit.load_secrets", return_value=RuntimeSecrets())
    def test_metrics_reads_persisted_snapshot(self, _secrets):
        self.db.set_meta(executor.KILL_KEY, "1")
        self.db.set_meta(executor.RUN_PREFIX + "example", json.dumps({"status": "running"}))
        self.db.set_meta(executor.BUDGET_PREFIX + "example", json.dumps({"reserved": 1.5, "actual": 0, "closed": False}))
        self.db.set_meta("exec_claim:example", json.dumps({"owner": "test", "ts": 1}))
        self.db.upsert_task({
            "task_id": "task1", "project": "test", "project_repo_path": "", "title": "test",
            "source_file": "executor", "content_sha256": "sha1", "raw_markdown": "",
            "status": "RUNNING",
        })
        with self.db._connect() as conn:
            conn.execute("INSERT INTO value_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         ("run", "node", 1, "start", "end", 1, 1, 2, 8))
        cockpit = CockpitServer(self.db, self.path, port=0)
        host, port = cockpit.server.server_address
        thread = threading.Thread(target=cockpit.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertEqual(host, "127.0.0.1")
            with urlopen(f"http://{host}:{port}/metrics", timeout=5) as response:
                self.assertIn("version=0.0.4", response.headers["Content-Type"])
                metrics = response.read().decode()
            for key in ("tasks", "runs", "agents_running", "kill_switch", "roi_attempts",
                        "roi_measured_attempts", "roi_valued_outputs", "verification_passed"):
                self.assertIn(f"quotapilot_{key} 1\n", metrics)
            self.assertIn("quotapilot_verification_failed 0\n", metrics)
            self.assertIn("quotapilot_running_runs 1\n", metrics)
            self.assertIn("quotapilot_active_run_claims 1\n", metrics)
            self.assertIn("quotapilot_budget_active_reservations 1\n", metrics)
            self.assertIn("quotapilot_budget_reserved_usd 1.5\n", metrics)
        finally:
            cockpit.shutdown()
            thread.join(timeout=5)


    def test_service_daemon_command_targets_daemon(self) -> None:
        cmd = _daemon_command()
        self.assertGreaterEqual(len(cmd), 3)
        self.assertEqual(cmd[-1], "daemon")
        self.assertTrue(any("fleet" in part or "fleet_hub" in part for part in cmd))


    def test_apply_settings_form_validation_and_persist(self) -> None:
        server = CockpitServer(self.db, self.path, port=0)
        updated = RuntimeSecrets(
            subscription_monthly_usd=10.0,
            paid_api_monthly_usd=5.0,
            paid_api_external_used_usd=1.0,
        )
        with patch("fleet_hub.cockpit.save_settings_patch") as save, patch(
            "fleet_hub.cockpit.load_secrets", return_value=updated
        ), patch("fleet_hub.cockpit.invalidate_telemetry_cache"), patch(
            "fleet_hub.cockpit.collect_cockpit_snapshot"
        ):
            ok, msg = server.apply_settings_form({"PAID_API_MONTHLY_USD": "-1"})
            self.assertFalse(ok)
            ok, msg = server.apply_settings_form({"PAID_API_MONTHLY_USD": "abc"})
            self.assertFalse(ok)
            ok, msg = server.apply_settings_form({"PAID_API_MONTHLY_USD": "5", "FLEET_PROXY": "http://proxy"})
            self.assertTrue(ok, msg)
            save.assert_called_once()
            self.assertEqual(save.call_args.args[0]["PAID_API_MONTHLY_USD"], "5")
        server.server.server_close()

    def test_route_guardrails_require_confirm_and_existing_plan(self) -> None:
        server = CockpitServer(self.db, self.path, port=0)
        host, port = server.server.server_address
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{host}:{port}"

        def post(path: str, payload: dict) -> tuple[int, dict]:
            req = Request(
                base + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        try:
            status, body = post("/api/route/apply", {"csrf": server.csrf_token, "run": "1", "budget": "1"})
            self.assertEqual(status, 400, body)
            self.assertEqual(body["error"], "confirm_required")
            status, body = post(
                "/api/route/apply",
                {"csrf": server.csrf_token, "run": "1", "confirm": "RUN", "budget": "1"},
            )
            self.assertEqual(status, 404)
            self.assertEqual(body["error"], "no_plan")
            status, body = post("/api/route/kill", {"csrf": server.csrf_token, "release": "1"})
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
        finally:
            server.shutdown()
            thread.join(timeout=5)


    def test_route_apply_advance_and_research_paths(self) -> None:
        server = CockpitServer(self.db, self.path, port=0)
        host, port = server.server.server_address
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{host}:{port}"

        fake_plan = SimpleNamespace(
            ok=True, goal="g", assignments=[{"node_id": "n1"}], est_cost=0.0, message="planned",
            to_dict=lambda: {"goal": "g", "assignments": [{"node_id": "n1"}], "ok": True},
        )
        fake_research = SimpleNamespace(ok=True, message="researched", backend="fake", report_path="", citations=[])

        def post(path: str, payload: dict) -> tuple[int, dict]:
            req = Request(
                base + path, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        try:
            with patch("fleet_hub.cockpit.build_plan", return_value=fake_plan), patch(
                "fleet_hub.cockpit.persist_plan"
            ), patch(
                "fleet_hub.executor.dispatch", return_value={"ok": True, "goal": "g", "calls": [], "executed": False}
            ):
                status, body = post("/api/route/apply", {"csrf": server.csrf_token, "goal": "g", "budget": "1"})
                self.assertEqual(status, 200, body)
            with patch(
                "fleet_hub.executor.advance_run", return_value={"run_id": "r1", "status": "running"}
            ), patch("fleet_hub.executor.run_summary", return_value={"run_id": "r1"}):
                status, body = post("/api/route/advance", {"csrf": server.csrf_token, "run_id": "r1"})
                self.assertEqual(status, 200, body)
            with patch("fleet_hub.deep_research.run_research", return_value=fake_research):
                status, body = post("/api/research", {"csrf": server.csrf_token, "query": "q"})
                self.assertEqual(status, 200, body)
                self.assertEqual(body["backend"], "fake")
        finally:
            server.shutdown()
            thread.join(timeout=5)


class TestSandboxVerify(unittest.TestCase):
    def test_preflight_requires_image_nonlocal_host_and_json(self) -> None:
        def docker_runner(argv, timeout):
            return CompletedProcess(argv, 0, "sha256:image" if "inspect" in argv else "24.0", "")

        def paseo_runner(argv, timeout):
            return CompletedProcess(argv, 0, '{"status": "running"}', "")

        secrets = RuntimeSecrets(sandbox_image="python:3.11", sandbox_paseo_host="sandbox:6779")
        with patch("fleet_hub.sandbox_verify.resolve_tool_bin", side_effect=lambda name: Path(f"/bin/{name}")):
            result = verify_sandbox_environment(secrets, docker_runner=docker_runner, paseo_runner=paseo_runner)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["runtime_proof_required"])

        local = RuntimeSecrets(sandbox_image="python:3.11", sandbox_paseo_host="127.0.0.1:6767")
        with patch("fleet_hub.sandbox_verify.resolve_tool_bin", side_effect=lambda name: Path(f"/bin/{name}")):
            result = verify_sandbox_environment(local, docker_runner=docker_runner, paseo_runner=paseo_runner)
        self.assertFalse(result["ok"])
        self.assertTrue(any(c["name"] == "paseo_host_non_local" and not c["ok"] for c in result["checks"]))

        missing = RuntimeSecrets()
        with patch("fleet_hub.sandbox_verify.resolve_tool_bin", return_value=None):
            result = verify_sandbox_environment(missing)
        self.assertFalse(result["ok"])


class TestHostDiscovery(unittest.TestCase):
    def test_online_hosts_supply_remote_models_and_local_duplicates_win(self):
        host = "ssh://builder?daemonPort=6767"
        offline = "wss://offline.example.org"
        bad = "wss://bad.example.org"
        rows = [
            None, {}, {"serverId": "builder", "status": "online", "source": {"key": "private"},
                       "targetDescription": "ssh://builder (daemon port 6767)"},
            {"serverId": "disabled", "enabled": False, "targetDescription": offline},
            {"serverId": "bad", "status": "online", "targetDescription": bad},
        ]
        responses = {
            ("host", "ls", "--json"): {"hosts": rows},
            ("provider", "ls", "--json"): [{"id": "codex"}],
            ("provider", "models", "codex", "--json"): [{"id": "local"}],
            ("provider", "ls", "--json", "--host", host): {"providers": [{"id": "codex"}]},
            ("provider", "models", "codex", "--json", "--host", host): {"models": [
                {"id": "remote"}, {"id": "local"},
            ]},
            ("provider", "ls", "--json", "--host", bad): "invalid response",
        }
        runner = Mock(side_effect=lambda args: responses[tuple(args)])
        catalog = load_paseo_catalog(RuntimeSecrets(), runner=runner, profiles=[])
        caps = build_capability_matrix(catalog)
        self.assertEqual(caps.find("codex", "local").host_id, "")
        self.assertEqual(caps.find("codex", "remote").host_id, "builder")
        plan = build_plan("Implement", catalog=catalog, secrets=RuntimeSecrets(), pools=[],
                          graph_override=TaskGraph(goal="Implement", nodes=[
                              TaskNode(id="n", title="Implement", type="implement"),
                          ]).to_dict(), model_overrides={"n": "codex/remote"})
        self.assertEqual(plan.assignments[0]["host_id"], "builder")
        self.assertTrue(executor.guard_assignment(plan.assignments[0], RuntimeSecrets()))
        self.assertNotIn("private", json.dumps(plan.to_dict()))
        self.assertIn("bad", " ".join(catalog.warnings))
