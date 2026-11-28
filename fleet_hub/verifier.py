"""Phase B verifier: independent acceptance gate for executor deliveries.

Borrowing from ``/goal``: **a task is not "done" until independent verification passes**.
The verifier runs the node's acceptance commands (tests / build / lint) *inside the task
worktree*, judges purely by exit code, enforces the write whitelist, and never trusts the
agent's own claim of completion.

It also owns the retry policy: bounded rounds, a cheap→expensive ("由廉入奢") escalation
chain of at most ``MAX_TIERS`` levels, stop on consecutive no-progress, and a *failure
summary* (not the full history) that is fed to the next attempt.

No network and no shell: commands are ``shlex``-split, executed without a shell, and only
allow-listed executables run.  Anything else is reported as a manual check and never counts
as a pass.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from .config import scrub_env

MAX_TIERS = 3
DEFAULT_MAX_ROUNDS = 3
DEFAULT_TIMEOUT_SEC = 600
OUTPUT_TAIL_CHARS = 2000
SUMMARY_MAX_CHARS = 1200

SAFE_EXECUTABLES: frozenset[str] = frozenset(
    {
        "python", "python3", "pytest", "ruff", "flake8", "mypy", "pyright", "black",
        "npm", "pnpm", "yarn", "node", "tsc", "eslint", "vitest", "jest",
        "make", "cargo", "go", "mvn", "gradle", "swift", "dotnet", "uv", "git",
    }
)
SAFE_GIT_SUBCOMMANDS: frozenset[str] = frozenset({"diff", "status", "log"})
SHELL_TOKENS: frozenset[str] = frozenset({"&&", "||", "|", ";", ">", ">>", "<", "&", "`"})

# Runner contract: (argv, cwd, env, timeout_sec) -> (exit_code, combined_output)
Runner = Callable[[list[str], Path, dict[str, str], int], tuple[int, str]]


@dataclass
class CommandResult:
    command: str
    exit_code: int | None
    ok: bool
    skipped: bool = False
    reason: str = ""
    output_tail: str = ""
    duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "ok": self.ok,
            "skipped": self.skipped,
            "reason": self.reason,
            "output_tail": self.output_tail,
            "duration_sec": round(self.duration_sec, 3),
        }


@dataclass
class VerifyResult:
    passed: bool
    reason: str
    commands: list[CommandResult] = field(default_factory=list)
    manual_checks: list[str] = field(default_factory=list)
    scope_violations: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "reason": self.reason,
            "commands": [c.to_dict() for c in self.commands],
            "manual_checks": list(self.manual_checks),
            "scope_violations": list(self.scope_violations),
            "changed_files": list(self.changed_files),
            "signature": self.signature,
        }

    def log_text(self) -> str:
        """Compact human log, stored as ``verify_output`` in the approval card."""
        lines = [f"VERIFY {'PASS' if self.passed else 'FAIL'}: {self.reason}"]
        for c in self.commands:
            status = "skip" if c.skipped else ("ok" if c.ok else f"exit={c.exit_code}")
            lines.append(f"  [{status}] {c.command}")
        for m in self.manual_checks:
            lines.append(f"  [manual] {m}")
        for v in self.scope_violations:
            lines.append(f"  [scope] {v}")
        return "\n".join(lines)[:6000]


# --------------------------------------------------------------------------- command parsing


def classify_acceptance(item: str) -> list[str] | None:
    """Return argv if ``item`` is a safe runnable command, else ``None`` (manual check)."""
    text = (item or "").strip()
    if not text or re.search(r"[\u4e00-\u9fff]", text):
        return None
    try:
        argv = shlex.split(text)
    except ValueError:
        return None
    if not argv or any(tok in SHELL_TOKENS for tok in argv):
        return None
    exe = os.path.basename(argv[0])
    if exe not in SAFE_EXECUTABLES:
        return None
    if exe == "git" and (len(argv) < 2 or argv[1] not in SAFE_GIT_SUBCOMMANDS):
        return None
    return argv


def detect_default_commands(worktree: Path) -> list[list[str]]:
    """Fallback when the node has no runnable acceptance command."""
    if (worktree / "tests").is_dir() and any((worktree / "tests").glob("test*.py")):
        return [["python", "-m", "unittest", "discover", "-s", "tests"]]
    pkg = worktree / "package.json"
    if pkg.is_file():
        try:
            scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, json.JSONDecodeError):
            scripts = {}
        if "test" in scripts:
            return [["npm", "test", "--silent"]]
    makefile = worktree / "Makefile"
    if makefile.is_file() and re.search(r"^test\s*:", makefile.read_text(errors="replace"), re.MULTILINE):
        return [["make", "test"]]
    return []


def _default_runner(argv: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str]:
    exe = argv[0]
    if exe in ("python", "python3") and shutil.which(exe) is None:
        argv = [sys.executable, *argv[1:]]
    try:
        proc = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        return 124, f"{out}\n[timeout after {timeout}s]"
    except OSError as exc:
        return 127, f"cannot execute {argv[0]}: {exc}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# --------------------------------------------------------------------------- scope check


def _git(worktree: Path, args: list[str]) -> str:
    proc = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"git {' '.join(args)} failed").strip()[:300])
    return proc.stdout


def git_changed_files(worktree: Path, base_sha: str = "") -> list[str]:
    """Files changed vs ``base_sha`` (committed) plus uncommitted/untracked files."""
    names: set[str] = set()
    if base_sha:
        names.update(n for n in _git(worktree, ["diff", "--name-only", f"{base_sha}..HEAD"]).splitlines() if n)
    for line in _git(worktree, ["status", "--porcelain", "--untracked-files=all"]).splitlines():
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path:
            names.add(path.strip('"'))
    return sorted(names)


def path_allowed(path: str, allowed: Iterable[str]) -> bool:
    for pat in allowed:
        pat = pat.strip()
        if not pat:
            continue
        if fnmatch.fnmatch(path, pat) or path == pat:
            return True
        if pat.endswith("/") and path.startswith(pat):
            return True
        if pat.endswith("/**") and path.startswith(pat[:-2]):
            return True
        if "/" not in pat and fnmatch.fnmatch(os.path.basename(path), pat):
            return True
    return False


def check_scope(changed: Iterable[str], allowed: Iterable[str], read_only: bool) -> list[str]:
    allowed = [a for a in allowed if a]
    out: list[str] = []
    for path in changed:
        if read_only:
            out.append(f"read-only task modified {path}")
        elif not allowed:
            out.append(f"{path} has no allowed_files declaration")
        elif not path_allowed(path, allowed):
            out.append(f"{path} is outside allowed_files")
    return out


# --------------------------------------------------------------------------- verification


def failure_signature(commands: list[CommandResult], scope: list[str]) -> str:
    """Stable fingerprint of *why* a round failed; equal signatures = no progress."""
    parts: list[str] = []
    for c in commands:
        if c.ok or c.skipped:
            continue
        tail = re.sub(r"\d+", "#", c.output_tail[-400:])
        parts.append(f"{c.command}|{c.exit_code}|{tail}")
    parts.extend(sorted(scope))
    if not parts:
        return ""
    return hashlib.sha1("\n".join(parts).encode("utf-8", "replace")).hexdigest()[:12]


def verify_worktree(
    worktree: Path | str,
    acceptance: Iterable[str] = (),
    *,
    allowed_files: Iterable[str] = (),
    read_only: bool = False,
    base_sha: str = "",
    timeout: int = DEFAULT_TIMEOUT_SEC,
    runner: Runner | None = None,
    changed_files_fn: Callable[[Path, str], list[str]] | None = None,
    keep_env: Iterable[str] = (),
) -> VerifyResult:
    """Run acceptance in ``worktree``.  Passes only if every runnable command exits 0,
    at least one command actually ran, and the write whitelist was respected."""
    wt = Path(worktree)
    run = runner or _default_runner
    if not str(worktree).strip() or not wt.is_dir():
        return VerifyResult(False, f"worktree not found: {wt}")

    env = scrub_env(os.environ, keep=keep_env)
    argvs: list[list[str]] = []
    manual: list[str] = []
    for item in acceptance:
        argv = classify_acceptance(item)
        if argv:
            argvs.append(argv)
        elif str(item).strip():
            manual.append(str(item).strip())
    if manual and not read_only:
        changed_manual = (changed_files_fn or git_changed_files)(wt, base_sha)
        return VerifyResult(
            False,
            "manual acceptance requires human review",
            manual_checks=manual,
            scope_violations=check_scope(changed_manual, allowed_files, read_only),
            changed_files=changed_manual,
        )
    if not argvs and not read_only:
        argvs = detect_default_commands(wt)

    results: list[CommandResult] = []
    for argv in argvs:
        started = time.monotonic()
        code, output = run(argv, wt, env, timeout)
        results.append(
            CommandResult(
                command=" ".join(shlex.quote(a) for a in argv),
                exit_code=code,
                ok=code == 0,
                output_tail=output[-OUTPUT_TAIL_CHARS:],
                duration_sec=time.monotonic() - started,
            )
        )

    try:
        changed = (changed_files_fn or git_changed_files)(wt, base_sha)
    except RuntimeError as exc:
        return VerifyResult(False, f"changed-files check failed: {exc}")
    scope = check_scope(changed, allowed_files, read_only)

    failed = [c for c in results if not c.ok]
    if not results and read_only and not scope:
        # Read-only nodes (spec/analysis/review) have no runnable acceptance; the gate is
        # "touched nothing"; the deliverable itself is reviewed by a human.
        reason = "read-only task: no files modified (manual review of output required)"
        passed = True
    elif not results:
        reason = "no runnable acceptance command (cannot judge done)"
        passed = False
    elif failed:
        reason = f"{len(failed)}/{len(results)} acceptance command(s) failed"
        passed = False
    elif scope:
        reason = f"{len(scope)} scope violation(s)"
        passed = False
    else:
        reason = f"{len(results)} acceptance command(s) passed"
        passed = True
    return VerifyResult(
        passed=passed,
        reason=reason,
        commands=results,
        manual_checks=manual,
        scope_violations=scope,
        changed_files=changed,
        signature="" if passed else failure_signature(results, scope) or hashlib.sha1(reason.encode()).hexdigest()[:12],
    )


# --------------------------------------------------------------------------- retry policy


@dataclass
class Attempt:
    round: int
    tier: int
    model: str
    passed: bool
    signature: str = ""
    reason: str = ""


@dataclass
class Decision:
    action: str  # "done" | "escalate" | "stop"
    reason: str


def decide_next(
    history: list[Attempt],
    *,
    tiers_total: int,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    budget_ok: bool = True,
) -> Decision:
    """Pure policy: done / escalate to the next (more expensive) tier / stop."""
    if not history:
        return Decision("stop", "no attempts recorded")
    last = history[-1]
    if last.passed:
        return Decision("done", "verification passed")
    if len(history) >= max(1, max_rounds):
        return Decision("stop", f"max_rounds={max_rounds} reached")
    if len(history) >= 2 and last.signature and history[-2].signature == last.signature:
        return Decision("stop", "no progress: same failure twice in a row")
    if last.tier + 1 >= min(tiers_total, MAX_TIERS):
        return Decision("stop", "escalation chain exhausted")
    if not budget_ok:
        return Decision("stop", "cost cap would be exceeded by another attempt")
    return Decision("escalate", f"escalate tier {last.tier} -> {last.tier + 1}")


def summarize_failure(result: VerifyResult, history: list[Attempt] | None = None, limit: int = SUMMARY_MAX_CHARS) -> str:
    """Short failure digest for the next attempt / approval card — never the full history."""
    lines = [f"Verification failed: {result.reason}."]
    if history:
        tried = ", ".join(f"r{a.round}:{a.model}" for a in history[-3:])
        lines.append(f"Previous attempts: {tried}.")
    for c in result.commands:
        if c.ok or c.skipped:
            continue
        tail = [ln for ln in c.output_tail.strip().splitlines() if ln.strip()][-12:]
        lines.append(f"$ {c.command}  -> exit {c.exit_code}")
        lines.extend(f"  {ln[:200]}" for ln in tail)
    for v in result.scope_violations[:5]:
        lines.append(f"Scope: {v}")
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 15] + "\n…(truncated)"
