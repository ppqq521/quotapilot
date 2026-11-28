"""Repeatable v1.0 GA release gate checks."""

from __future__ import annotations

import base64
import http.client
import json
import subprocess
import tomllib
import zipfile
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .config import DB_PATH, HUB_ROOT, RuntimeSecrets, load_secrets
from .sandbox_verify import verify_sandbox_environment


MetricFetcher = Callable[[str, float], str]


def _fetch_metrics(url: str, timeout: float) -> str:
    port = load_secrets().fleet_port
    if url == f"http://127.0.0.1:{port}/metrics":
        password = DB_PATH.with_name("cockpit.password").read_text(encoding="ascii")
        auth = base64.b64encode(f"quotapilot:{password}".encode()).decode("ascii")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.request("GET", "/metrics", headers={"Authorization": "Basic " + auth})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"metrics returned HTTP {response.status}")
            return response.read().decode("utf-8", "replace")
        finally:
            conn.close()
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def evaluate_release_gate(
    *,
    repo_root: Path = HUB_ROOT,
    secrets: RuntimeSecrets | None = None,
    metrics_url: str | None = None,
    metric_fetcher: MetricFetcher | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str, blocking: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "blocking": blocking})

    pyproject = repo_root / "pyproject.toml"
    try:
        version = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    except Exception as exc:  # noqa: BLE001 - gate must fail closed
        version = ""
        record("package_version", False, f"cannot read pyproject: {type(exc).__name__}")
    else:
        record("package_version", version == "2.4.0", f"found {version or 'empty'}, expected 2.4.0")

    required_docs = [
        "README.md", "CHANGELOG.md", "docs/RELEASE-PLAN.md", "docs/RELEASE-ARTIFACTS.md",
        "docs/RELEASE-SMOKE.md", "docs/RELEASE-RUNBOOK.md", "docs/RELEASE-LINUX-VERIFICATION.md", "CREDITS.md", "LICENSE",
    ]
    missing = [name for name in required_docs if not (repo_root / name).exists()]
    record("release_docs", not missing, "missing: " + ", ".join(missing) if missing else "all present")

    try:
        sandbox = verify_sandbox_environment(secrets or RuntimeSecrets())
        failed = [c["name"] for c in sandbox["checks"] if not c["ok"]]
        record("sandbox_preflight", sandbox["ok"], "failed: " + ", ".join(failed) if failed else "all passed")
    except Exception as exc:  # noqa: BLE001
        record("sandbox_preflight", False, f"{type(exc).__name__}: {exc}")

    wheels = sorted((repo_root / "dist").glob("*.whl"))
    if not wheels:
        record("package_artifact", False, "no wheel in dist/; run `uv build`")
    else:
        wheel = wheels[-1]
        try:
            with zipfile.ZipFile(wheel) as z:
                meta = z.read([n for n in z.namelist() if n.endswith("METADATA")][0]).decode("utf-8", "replace")
                entry = z.read([n for n in z.namelist() if n.endswith("entry_points.txt")][0]).decode("utf-8", "replace")
            ok = "Name: quotapilot" in meta and "Version: 2.4.0" in meta and "pro = fleet_hub.cli_entry:main" in entry
            record("package_artifact", ok, wheel.name)
        except Exception as exc:  # noqa: BLE001
            record("package_artifact", False, f"{wheel.name}: {type(exc).__name__}")

    fetcher = metric_fetcher or _fetch_metrics
    try:
        url = metrics_url or f"http://127.0.0.1:{(secrets or load_secrets()).fleet_port}/metrics"
        metrics = fetcher(url, timeout)
        record("metrics_scrape", "quotapilot_kill_switch" in metrics, "loopback /metrics returned Prometheus text")
    except Exception as exc:  # noqa: BLE001
        record("metrics_scrape", False, f"{type(exc).__name__}: {exc}")

    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            capture_output=True, text=True, timeout=10,
        )
        dirty = proc.stdout.strip()
        record("git_clean", proc.returncode == 0 and not dirty, dirty[:300] or "clean")
    except Exception as exc:  # noqa: BLE001
        record("git_clean", False, f"{type(exc).__name__}: {exc}")

    blocking = [c for c in checks if c["blocking"]]
    return {
        "ok": all(c["ok"] for c in blocking),
        "checks": checks,
        "blocking_failures": [c["name"] for c in blocking if not c["ok"]],
        "note": "This gate checks local evidence only; deployment-side proof is still required.",
    }


def render_release_gate(result: dict[str, Any]) -> str:
    lines = [f"Release gate: {'GO' if result['ok'] else 'NO-GO'}"]
    for check in result["checks"]:
        lines.append(f"  [{'ok' if check['ok'] else 'FAIL'}] {check['name']}: {check['detail']}")
    if result["blocking_failures"]:
        lines.append("Blocking failures: " + ", ".join(result["blocking_failures"]))
    lines.append(result["note"])
    return "\n".join(lines)
