"""Preview isolation for high-autonomy tasks without invoking a container runtime."""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from .config import scrub_env

METADATA_NETWORK = ipaddress.ip_network("169.254.0.0/16")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")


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
    argv = ("docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user=65534:65534", "--", image, *command)
    return SandboxPreview(backend, argv, tuple(sorted(domains)), network_allowed,
                          tuple(violations), tuple(removed))
