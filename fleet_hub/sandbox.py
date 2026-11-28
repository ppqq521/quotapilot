"""Preview and enforce isolation for high-autonomy tasks."""

from __future__ import annotations

import ipaddress
import os
import re
import subprocess
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from .config import scrub_env

METADATA_NETWORK = ipaddress.ip_network("169.254.0.0/16")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")


SandboxRunner = Callable[[tuple[str, ...], dict[str, str], float], subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class SandboxResult:
    """Outcome of a dry-run preview or an enforced sandbox execution."""

    ok: bool
    executed: bool
    argv: tuple[str, ...]
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    violations: tuple[str, ...] = ()
    removed_env_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class SandboxPreview:
    backend: str
    argv: tuple[str, ...]
    allowed_domains: tuple[str, ...]
    network_allowed: bool
    violations: tuple[str, ...]
    removed_env_keys: tuple[str, ...]
    blocked_networks: tuple[str, ...] = (str(METADATA_NETWORK),)
    network_default: str = "deny"

    @property
    def ok(self) -> bool:
        return not self.violations


def _domain(name: str) -> str:
    return name.lower().removesuffix(".")


def _current_user() -> str:
    uid = getattr(os, "getuid", None)
    gid = getattr(os, "getgid", None)
    if callable(uid) and callable(gid):
        return f"{uid()}:{gid()}"
    return "65534:65534"


def _public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip not in METADATA_NETWORK and ip.is_global and not ip.is_multicast


def preview_sandbox(
    image: str,
    command: Sequence[str],
    *,
    backend: str = "docker",
    allowed_domains: Collection[str] = (),
    destinations: Mapping[str, Sequence[str]] | None = None,
    mcp: Collection[str] = (),
    allowed_mcp: Collection[str] = (),
    plugins: Collection[str] = (),
    allowed_plugins: Collection[str] = (),
    env: Mapping[str, str] | None = None,
    dry_run: bool = True,
    workdir: str | None = None,
    mounts: Sequence[tuple[str, str]] = (),
    user: str = "65534:65534",
) -> SandboxPreview:
    """Evaluate exact host names against caller-supplied DNS answers.

    Docker always uses network=none. Allowlist decisions are inputs for a
    future enforcing backend. MCP and plugin entries should be pinned IDs
    supplied by the caller, e.g. an ID with a trusted digest.
    """
    if not dry_run:
        raise ValueError("Sandbox execution is unavailable")
    if backend != "docker":
        raise NotImplementedError(f"Sandbox backend unavailable: {backend}")
    if not image or image.startswith("-") or any(c.isspace() or c == "\0" for c in image):
        raise ValueError("Invalid Docker image reference")
    if isinstance(command, str) or not command or any("\0" in arg for arg in command):
        raise ValueError("Provide a container command as argv")

    domains = {_domain(name) for name in allowed_domains}
    violations = [f"invalid allowlisted domain: {name}" for name in sorted(domains)
                  if len(name) > 253 or not _DOMAIN.fullmatch(name)]
    for name, addresses in (destinations or {}).items():
        if _domain(name) not in domains:
            violations.append(f"domain is not allowlisted: {name}")
        if not addresses or isinstance(addresses, str) or not all(map(_public_address, addresses)):
            violations.append(f"destination has missing, invalid or blocked addresses: {name}")
    network_allowed = bool(destinations) and not violations
    violations.extend(f"MCP is not allowlisted: {name}" for name in sorted(set(mcp) - set(allowed_mcp)))
    violations.extend(f"plugin is not allowlisted: {name}" for name in sorted(set(plugins) - set(allowed_plugins)))

    source_env = dict(os.environ if env is None else env)
    removed = sorted(source_env.keys() - scrub_env(source_env).keys())
    if workdir and (not workdir.startswith("/") or "\0" in workdir):
        raise ValueError("Invalid container workdir")
    mount_args: list[str] = []
    for pair in mounts:
        if len(pair) != 2 or not all(isinstance(p, str) and p.startswith("/") and "\0" not in p for p in pair):
            raise ValueError("Mounts must be absolute (host, container) pairs")
        mount_args.extend(["-v", f"{pair[0]}:{pair[1]}"])
    argv = ("docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--user={user}", *mount_args, *(["-w", workdir] if workdir else []),
            "--", image, *command)
    return SandboxPreview(backend, argv, tuple(sorted(domains)), network_allowed,
                          tuple(violations), tuple(removed))


def execute_sandbox(
    image: str,
    command: Sequence[str],
    *,
    backend: str = "docker",
    allowed_domains: Collection[str] = (),
    destinations: Mapping[str, Sequence[str]] | None = None,
    mcp: Collection[str] = (),
    allowed_mcp: Collection[str] = (),
    plugins: Collection[str] = (),
    allowed_plugins: Collection[str] = (),
    env: Mapping[str, str] | None = None,
    dry_run: bool = True,
    runner: SandboxRunner | None = None,
    timeout: float = 120.0,
    workdir: str | None = None,
    mounts: Sequence[tuple[str, str]] = (),
    user: str = "65534:65534",
) -> SandboxResult:
    """Validate policy, then optionally execute the container command.

    Network egress is deny-by-default. Until a controlled egress backend is
    implemented, a policy that requests network access is rejected instead of
    silently falling back to host networking.
    """
    preview = preview_sandbox(
        image,
        command,
        backend=backend,
        allowed_domains=allowed_domains,
        destinations=destinations,
        mcp=mcp,
        allowed_mcp=allowed_mcp,
        plugins=plugins,
        allowed_plugins=allowed_plugins,
        env=env,
        dry_run=True,
        workdir=workdir,
        mounts=mounts,
        user=user,
    )
    violations = list(preview.violations)
    if not dry_run and preview.network_allowed:
        violations.append("network egress backend unavailable; controlled egress is required before execution")

    if violations:
        return SandboxResult(
            ok=False,
            executed=False,
            argv=preview.argv,
            violations=tuple(violations),
            removed_env_keys=preview.removed_env_keys,
        )
    if dry_run:
        return SandboxResult(
            ok=True,
            executed=False,
            argv=preview.argv,
            removed_env_keys=preview.removed_env_keys,
        )

    source_env = dict(os.environ if env is None else env)
    safe_env = scrub_env(source_env)
    invoke: SandboxRunner = runner or (
        lambda argv, child_env, child_timeout: subprocess.run(
            argv,
            env=child_env,
            capture_output=True,
            text=True,
            timeout=child_timeout,
            check=False,
        )
    )
    try:
        proc = invoke(preview.argv, safe_env, timeout)
    except Exception as exc:  # noqa: BLE001 - runner errors must fail closed
        return SandboxResult(
            ok=False,
            executed=True,
            argv=preview.argv,
            stderr=f"{type(exc).__name__}: {exc}",
            violations=(f"sandbox runner failed: {type(exc).__name__}",),
            removed_env_keys=preview.removed_env_keys,
        )

    return SandboxResult(
        ok=proc.returncode == 0,
        executed=True,
        argv=preview.argv,
        returncode=proc.returncode,
        stdout=str(proc.stdout or ""),
        stderr=str(proc.stderr or ""),
        removed_env_keys=preview.removed_env_keys,
    )


def make_sandbox_runner(
    image: str,
    *,
    workdir: str = "/workspace",
    allowed_domains: Collection[str] = (),
    allowed_mcp: Collection[str] = (),
    allowed_plugins: Collection[str] = (),
    user: str | None = None,
    runner: SandboxRunner | None = None,
):
    """Return a verifier-compatible runner that executes commands inside a container."""
    container_user = user or _current_user()

    def run(argv: Sequence[str], cwd: str | os.PathLike[str], env: Mapping[str, str], timeout: float) -> tuple[int, str]:
        result = execute_sandbox(
            image,
            argv,
            allowed_domains=allowed_domains,
            allowed_mcp=allowed_mcp,
            allowed_plugins=allowed_plugins,
            env=env,
            dry_run=False,
            runner=runner,
            timeout=float(timeout),
            workdir=workdir,
            mounts=[(str(cwd), workdir)],
            user=container_user,
        )
        output = result.stdout + result.stderr
        if result.violations:
            output += "\n[sandbox] " + "; ".join(result.violations)
        return (result.returncode if result.returncode is not None else 1), output

    return run
