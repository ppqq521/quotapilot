from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from fleet_hub.burn_advisor import compute_routing_verdict
from fleet_hub.cli_entry import main as packaged_main
from fleet_hub.cockpit_ui import render_cockpit_page
from fleet_hub.config import RuntimeSecrets, load_secrets
from fleet_hub.db import FleetDB
from fleet_hub.telemetry import _probe_colab, _probe_flow_genie


class TestProProfile(unittest.TestCase):
    def _load(self, text: str) -> RuntimeSecrets:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "secrets.env"
            path.write_text(text, encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                return load_secrets(path)

    def test_pro_defaults_do_not_guess_ultra_quotas(self) -> None:
        secrets = self._load("FLEET_PLAN=pro\n")
        self.assertEqual(secrets.plan, "pro")
        self.assertEqual(secrets.plan_label, "Pro")
        self.assertEqual(secrets.product_name, "Google AI Pro Maximizer")
        self.assertEqual(secrets.flow_monthly_credits, 1000.0)
        self.assertEqual(secrets.colab_monthly_cu, 200.0)
        self.assertEqual(secrets.paid_api_monthly_usd, 10.0)
        self.assertEqual(secrets.subscription_monthly_usd, 19.99)
        self.assertEqual(secrets.storage_tb, 5.0)
        self.assertTrue(secrets.auto_calibrate_quotas)

    def test_ultra_profile_preserves_legacy_defaults(self) -> None:
        secrets = self._load("FLEET_PLAN=ultra\n")
        self.assertEqual(secrets.plan, "ultra20")
        self.assertEqual(secrets.plan_label, "Ultra")
        self.assertEqual(secrets.plan_tier_label, "Ultra 20x")
        self.assertEqual(secrets.flow_monthly_credits, 25000.0)
        self.assertEqual(secrets.colab_monthly_cu, 2000.0)
        self.assertEqual(secrets.paid_api_monthly_usd, 100.0)
        self.assertEqual(secrets.subscription_monthly_usd, 199.99)
        self.assertEqual(secrets.storage_tb, 30.0)

    def test_ultra5_profile_uses_official_mid_tier(self) -> None:
        secrets = self._load("FLEET_PLAN=ultra5\n")
        self.assertEqual(secrets.plan_tier_label, "Ultra 5x")
        self.assertEqual(secrets.flow_monthly_credits, 10000.0)
        self.assertEqual(secrets.colab_monthly_cu, 1000.0)
        self.assertEqual(secrets.paid_api_monthly_usd, 40.0)
        self.assertEqual(secrets.subscription_monthly_usd, 99.99)
        self.assertEqual(secrets.storage_tb, 20.0)

    def test_pro_routing_without_claude_uses_gemini_and_no_roi(self) -> None:
        secrets = RuntimeSecrets(plan="pro", subscription_monthly_usd=0.0)
        verdict = compute_routing_verdict(
            [{"pool": "agy_gemini_weekly", "pct": 80.0}],
            lens_stats={"d7_usd": 400.0, "d7_calls": 100},
            now=datetime(2026, 11, 26),
            secrets=secrets,
        )
        self.assertEqual(verdict["recommended_coding_model"], "antigravity/gemini-4-neon")
        self.assertEqual(verdict["lens_roi_x"], 0.0)
        self.assertNotIn("AI Ultra", verdict["headline_zh"])

    def test_model_overrides_and_actual_subscription_roi(self) -> None:
        secrets = RuntimeSecrets(
            plan="pro",
            subscription_monthly_usd=20.0,
            coding_model="antigravity/custom-code",
            routing_triage_model="antigravity/custom-flash",
        )
        verdict = compute_routing_verdict(
            [{"pool": "agy_gemini_weekly", "pct": 80.0}],
            lens_stats={"d7_usd": 40.0, "d7_calls": 100},
            now=datetime(2026, 11, 26),
            secrets=secrets,
        )
        self.assertEqual(verdict["recommended_coding_model"], "antigravity/custom-code")
        self.assertEqual(verdict["recommended_triage_model"], "antigravity/custom-flash")
        self.assertEqual(verdict["lens_roi_x"], 2.0)

    def test_pro_ui_branding_presets_and_secret_redaction(self) -> None:
        notify_secret = "tgram://123456:SUPER_SECRET_TOKEN/987654321"
        page = render_cockpit_page(
            runtime=RuntimeSecrets(plan="pro", fleet_notify_urls=notify_secret),
            csrf_token="a" * 48,
            awaiting=[],
            others=[],
            pools=[],
            advisor=[],
            bridges=[],
            repos=[],
            privacy=True,
            lang="zh",
        )
        self.assertIn("Google AI Pro Maximizer", page)
        self.assertIn("Pro 算力参谋", page)
        self.assertIn("Pro ($10)", page)
        self.assertNotIn("Ultra ($50)", page)
        self.assertNotIn(notify_secret, page)
        self.assertIn("已配置（留空保持不变）", page)

    def test_colab_auto_calibrates_and_manual_override_wins(self) -> None:
        def _proc(balance: float) -> mock.Mock:
            return mock.Mock(
                returncode=0,
                stdout=(
                    f"Current balance: {balance} compute units\n"
                    "Usage rate: 0.0/hr\nActive assignments: 0\n"
                ),
                stderr="",
            )

        with tempfile.TemporaryDirectory() as td:
            db = FleetDB(Path(td) / "test.sqlite")
            with (
                mock.patch(
                    "fleet_hub.telemetry.load_secrets",
                    return_value=RuntimeSecrets(plan="pro", colab_monthly_cu=0.0, auto_calibrate_quotas=True),
                ),
                mock.patch("fleet_hub.telemetry.resolve_tool_bin", return_value=Path("/usr/local/bin/colab")),
                mock.patch("fleet_hub.telemetry.subprocess.run", side_effect=[_proc(100.0), _proc(40.0)]),
            ):
                first = _probe_colab(db)
                second = _probe_colab(db)
            self.assertEqual(first["pct"], 100.0)
            self.assertEqual(second["pct"], 40.0)
            self.assertEqual(second["meta"]["budget_source"], "auto_observed_max")
            self.assertEqual(second["meta"]["budget_cu"], 100.0)

            with (
                mock.patch(
                    "fleet_hub.telemetry.load_secrets",
                    return_value=RuntimeSecrets(plan="pro", colab_monthly_cu=200.0, auto_calibrate_quotas=True),
                ),
                mock.patch("fleet_hub.telemetry.resolve_tool_bin", return_value=Path("/usr/local/bin/colab")),
                mock.patch("fleet_hub.telemetry.subprocess.run", return_value=_proc(40.0)),
            ):
                manual = _probe_colab(db)
            self.assertEqual(manual["pct"], 20.0)
            self.assertEqual(manual["meta"]["budget_source"], "manual")

    def test_flow_auto_calibrates_from_highest_live_balance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = FleetDB(root / "test.sqlite")
            fake_python = root / "python"
            fake_python.touch()
            outputs = [
                mock.Mock(returncode=0, stdout='{"status":"ok","authenticated":true,"credits":10000}', stderr=""),
                mock.Mock(returncode=0, stdout='{"status":"ok","authenticated":true,"credits":4000}', stderr=""),
            ]
            with (
                mock.patch(
                    "fleet_hub.telemetry.load_secrets",
                    return_value=RuntimeSecrets(plan="pro", flow_monthly_credits=0.0, auto_calibrate_quotas=True),
                ),
                mock.patch("fleet_hub.telemetry.resolve_tool_bin", return_value=root / "gflow"),
                mock.patch("fleet_hub.telemetry.GFLOW_PYTHON_CANDIDATE", fake_python),
                mock.patch("fleet_hub.telemetry.subprocess.run", side_effect=outputs),
            ):
                first = _probe_flow_genie(db, privacy=True)
                second = _probe_flow_genie(db, privacy=True)
            self.assertEqual(first["pct"], 100.0)
            self.assertEqual(second["pct"], 40.0)
            self.assertEqual(second["meta"]["budget_source"], "auto_observed_max")
            self.assertEqual(second["meta"]["budget_credits"], 10000.0)

    def test_packaged_entrypoint_loads_package_cli(self) -> None:
        with mock.patch("sys.argv", ["pro", "--help"]), self.assertRaises(SystemExit) as ctx:
            packaged_main()
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
