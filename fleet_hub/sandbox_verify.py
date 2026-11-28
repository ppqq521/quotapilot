"""Deployment preflight for the enforced sandbox boundary.

This verifies that the configured container image exists and that the configured
Paseo daemon endpoint is reachable and not the caller's local daemon. It does not
replace runtime proof: an operator still has to demonstrate that the remote
Paseo daemon and its Agent child processes run inside the container runtime.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any, Callable

from .config import RuntimeSecrets, resolve_tool_bin


Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


def verify_sandbox_environment(
    secrets: RuntimeSecrets,
    *,
    docker_runner: Runner | None = None,
    paseo_runner: Runner | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    image = str(getattr(secrets, "sandbox_image", "") or "").strip()
    host = str(getattr(secrets, "sandbox_paseo_host", "") or "").strip()
    record("sandbox_image_configured", bool(image), image or "FLEET_SANDBOX_IMAGE is empty")

    docker_bin = resolve_tool_bin("docker")
    record("docker_binary", docker_bin is not None, str(docker_bin or "docker not found"))
    if docker_bin is not None:
        docker_runner = docker_runner or _run
        try:
            proc = docker_runner([str(docker_bin), "version", "--format", "{{.Server.Version}}"], timeout)
            record("docker_daemon", proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()[:200])
        except Exception as exc:  # noqa: BLE001 - preflight must fail closed
            record("docker_daemon", False, f"{type(exc).__name__}: {exc}")
        if image:
            try:
                proc = docker_runner([str(docker_bin), "image", "inspect", image, "--format", "{{.Id}}"], timeout)
                record("sandbox_image_present", proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()[:200])
            except Exception as exc:  # noqa: BLE001
                record("sandbox_image_present", False, f"{type(exc).__name__}: {exc}")

    record("paseo_host_configured", bool(host), host or "FLEET_SANDBOX_PASEO_HOST is empty")
    local_hosts = {"localhost:6767", "127.0.0.1:6767", "::1:6767"}
    record(
        "paseo_host_non_local",
        bool(host) and host not in local_hosts,
        "must not point at the caller's local Paseo daemon",
    )
    paseo_bin = resolve_tool_bin("paseo")
    record("paseo_binary", paseo_bin is not None, str(paseo_bin or "paseo not found"))
    if host and paseo_bin is not None:
        paseo_runner = paseo_runner or _run
        try:
            proc = paseo_runner([str(paseo_bin), f"--host={host}", "status", "--json"], timeout)
            detail = (proc.stdout or proc.stderr or "").strip()[:200]
            record("paseo_endpoint_reachable", proc.returncode == 0, detail)
            if proc.returncode == 0 and proc.stdout.strip():
                try:
                    json.loads(proc.stdout)
                    record("paseo_endpoint_json", True, "valid JSON")
                except json.JSONDecodeError:
                    record("paseo_endpoint_json", False, "status did not return JSON")
        except Exception as exc:  # noqa: BLE001
            record("paseo_endpoint_reachable", False, f"{type(exc).__name__}: {exc}")

    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "runtime_proof_required": True,
        "note": "Endpoint reachability is not proof that Agent child processes run inside the container runtime.",
    }
