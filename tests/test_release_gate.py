"""Release gate checks."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from fleet_hub import cli, release_gate


class TestReleaseGate(unittest.TestCase):
    def _repo(self, root: Path) -> None:
        (root / "pyproject.toml").write_text('[project]\nversion = "2.4.0"\n', encoding="utf-8")
        for name in ("README.md", "CHANGELOG.md", "CREDITS.md", "LICENSE"):
            (root / name).write_text("x", encoding="utf-8")
        (root / "docs").mkdir()
        for name in ("RELEASE-PLAN.md", "RELEASE-ARTIFACTS.md", "RELEASE-SMOKE.md", "RELEASE-RUNBOOK.md", "RELEASE-LINUX-VERIFICATION.md"):
            (root / "docs" / name).write_text("x", encoding="utf-8")
        dist = root / "dist"
        dist.mkdir()
        with zipfile.ZipFile(dist / "quotapilot-2.4.0-py3-none-any.whl", "w") as z:
            z.writestr("quotapilot-2.4.0.dist-info/METADATA", "Metadata-Version: 2.4\nName: quotapilot\nVersion: 2.4.0\n")
            z.writestr("quotapilot-2.4.0.dist-info/entry_points.txt", "[console_scripts]\npro = fleet_hub.cli_entry:main\n")

    def test_gate_go_when_local_checks_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._repo(root)
            sandbox = {"ok": True, "checks": [{"name": "sandbox_image_configured", "ok": True}]}
            with patch("fleet_hub.release_gate.verify_sandbox_environment", return_value=sandbox), patch(
                "fleet_hub.release_gate.subprocess.run",
                return_value=CompletedProcess(["git"], 0, "", ""),
            ):
                result = release_gate.evaluate_release_gate(
                    repo_root=root,
                    metric_fetcher=lambda url, timeout: "quotapilot_kill_switch 0\n",
                )
            self.assertTrue(result["ok"], result)
            self.assertIn("Release gate: GO", release_gate.render_release_gate(result))

    def test_release_gate_cli_loads_runtime_secrets(self) -> None:
        from types import SimpleNamespace
        sentinel = object()
        seen = {}
        def fake_gate(**kwargs):
            seen.update(kwargs)
            return {"ok": True, "checks": [], "blocking_failures": [], "note": ""}
        with patch("fleet_hub.cli.load_secrets", return_value=sentinel), patch("fleet_hub.cli.evaluate_release_gate", side_effect=fake_gate):
            rc = cli.cmd_release_gate(SimpleNamespace(json=False))
        self.assertEqual(rc, 0)
        self.assertIs(seen.get("secrets"), sentinel)

    def test_gate_no_go_when_version_docs_sandbox_or_metrics_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._repo(root)
            (root / "pyproject.toml").write_text('[project]\nversion = "2.3.0"\n', encoding="utf-8")
            (root / "docs" / "RELEASE-SMOKE.md").unlink()
            sandbox = {"ok": False, "checks": [{"name": "sandbox_image_configured", "ok": False}]}
            with patch("fleet_hub.release_gate.verify_sandbox_environment", return_value=sandbox), patch(
                "fleet_hub.release_gate.subprocess.run",
                return_value=CompletedProcess(["git"], 0, " M x\n", ""),
            ):
                result = release_gate.evaluate_release_gate(
                    repo_root=root,
                    metric_fetcher=lambda url, timeout: "no metrics",
                )
            self.assertFalse(result["ok"])
            self.assertIn("package_version", result["blocking_failures"])
            self.assertIn("release_docs", result["blocking_failures"])
            self.assertIn("sandbox_preflight", result["blocking_failures"])
            self.assertIn("metrics_scrape", result["blocking_failures"])
            self.assertIn("git_clean", result["blocking_failures"])


if __name__ == "__main__":
    unittest.main()
