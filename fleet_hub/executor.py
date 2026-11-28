"""Phase B executor: turn Phase A assignments into (dry-run by default) Paseo dispatches.

Safety model (all enforced here, in code, not by convention):

* ``dispatch(..., dry_run=True)`` is the default and **only returns the Paseo calls** that
  would be made (CLI argv + equivalent MCP ``create_workspace``/``create_agent`` payloads).
  Nothing is created, no DB row is written.
* A real run needs: caller passes ``dry_run=False`` explicitly, ``FLEET_ROUTER_ENABLED=1``,
  ``FLEET_AUTOPILOT_LEVEL`` in ``assisted|auto``, ``FLEET_EXECUTOR_DRY_RUN=0``, the kill switch
  released, and a finite cost cap that the plan (RealCost) fits under.
* Every agent runs in its own Paseo-managed git worktree on a ``bot/*`` branch
  (the Red-Zone pre-push hook blocks pushing those), with ``notifyOnFinish``.
* Claude-family models only run through ``antigravity``; the fake ``claude`` provider
  (deepseek tunnel) is refused here even if a hand-edited plan asks for it.
* Conflicting ``*_API_KEY`` / OAuth env vars are scrubbed before any subprocess.
* Delivery is verified independently (``verifier``), then registered as a Yellow-Zone
  approval.  **Merging into main is never done here** — ``worktree.approve_task`` is only
  reachable by a human (CLI ``pro approve`` / cockpit / approval-center checkbox).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import RuntimeSecrets, load_secrets, resolve_tool_bin, scrub_env, wrap_cmd
from .sandbox import make_sandbox_runner
from .notifier import notify_event
from .router import FORBIDDEN_MODES, parse_cost_caps
from .taskgraph import READ_ONLY_TYPES
from .value_ledger import record_attempt
from .verifier import (
    DEFAULT_MAX_ROUNDS,
    MAX_TIERS,
    Attempt,
    VerifyResult,
    decide_next,
    summarize_failure,
    verify_worktree,
)

RUN_PREFIX = "exec_run:"
BUDGET_PREFIX = "exec_budget:"
INDEX_KEY = "exec_run_index"
KILL_KEY = "executor_kill_switch"
GOOGLE_COMPUTE_PROVIDERS = frozenset({"antigravity", "gemini", "google"})
FINISHED_STATUSES = frozenset({"idle", "closed", "error", "failed", "stopped"})
SUBAGENT_RULES = (
    "Rules: work ONLY inside this git worktree; edit only the allowed files; "
    "never push, never merge into main, never touch other worktrees; "
    "do not spawn or delegate to further agents (no unbounded fan-out); "
    "do not print or exfiltrate credentials; run the acceptance commands before finishing."
)
_LOCK = threading.RLock()


def _csv(value: Any) -> list[str]:
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _claim_key(run_id: str) -> str:
    return f"exec_claim:{run_id}"


def _claim_run(db: Any, run_id: str, owner: str, ttl_sec: float = 60.0) -> bool:
    """Atomically claim a run across processes; stale claims expire after TTL."""
    key = _claim_key(run_id)
    now = time.time()
    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        try:
            current = json.loads(row["value"]) if row else {}
        except (TypeError, json.JSONDecodeError):
            current = {}
        current_owner = str(current.get("owner") or "")
        current_ts = float(current.get("ts") or 0)
        if current_owner and current_owner != owner and now - current_ts < ttl_sec:
            return False
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps({"owner": owner, "ts": now})),
        )
    return True


def _release_claim(db: Any, run_id: str, owner: str) -> None:
    key = _claim_key(run_id)
    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return
        try:
            current = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            current = {}
        if str(current.get("owner") or "") == owner:
            conn.execute("DELETE FROM meta WHERE key = ?", (key,))


def _budget_key(run_id: str) -> str:
    return f"{BUDGET_PREFIX}{run_id}"


def reserve_budget(db: Any, run_id: str, amount: float, cap: float | None) -> tuple[bool, str]:
    """Atomically reserve RealCost across all active runs."""
    if cap is None or not math.isfinite(cap) or cap < 0:
        return False, "未设置有效的全局成本上限，拒绝真跑"
    if not math.isfinite(amount) or amount < 0:
        return False, "预算预留必须是有限非负值"
    key = _budget_key(run_id)
    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT key, value FROM meta WHERE substr(key, 1, ?) = ?", (len(BUDGET_PREFIX), BUDGET_PREFIX)).fetchall()
        reserved = 0.0
        own_previous = 0.0
        for row in rows:
            if row["key"] == key:
                continue
            try:
                data = json.loads(row["value"])
                if data.get("closed"):
                    continue
                reserved += float(data.get("reserved") or 0)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        own = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if own:
            try:
                own_previous = float(json.loads(own["value"]).get("reserved") or 0)
            except (TypeError, ValueError, json.JSONDecodeError):
                own_previous = 0.0
        projected = reserved + amount
        if projected > cap + 1e-9:
            return False, f"全局预算预留 ${projected:.4f} 超出上限 ${cap:.2f}（已预留 ${reserved:.4f}）"
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps({"reserved": amount, "actual": 0.0, "closed": False})),
        )
    return True, ""


def record_budget_actual(db: Any, run_id: str, actual: float) -> None:
    """Close a run's reservation with its actual spend."""
    key = _budget_key(run_id)
    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return
        try:
            data = json.loads(row["value"])
        except json.JSONDecodeError:
            data = {}
        data["actual"] = float(actual)
        data["reserved"] = 0.0
        data["closed"] = True
        conn.execute("UPDATE meta SET value = ? WHERE key = ?", (json.dumps(data), key))


def release_budget(db: Any, run_id: str) -> None:
    with db._connect() as conn:
        conn.execute("DELETE FROM meta WHERE key = ?", (_budget_key(run_id),))


class ExecutorError(RuntimeError):
    """Raised for Paseo CLI failures during a real run."""


# --------------------------------------------------------------------------- Paseo client


class PaseoClient:
    """Thin ``paseo`` CLI wrapper.  Tests inject a fake with the same three methods."""

    def __init__(self, binary: Path | None = None, keep_env: str = "", timeout: float = 120.0,
                 host: str = "") -> None:
        self.binary = binary or resolve_tool_bin("paseo")
        self.keep_env = [k for k in keep_env.replace(";", ",").split(",") if k.strip()]
        self.timeout = timeout
        self.host = str(host or "").strip()

    def _exec(self, args: list[str], cwd: str | None = None) -> str:
        if self.binary is None:
            raise ExecutorError("未找到 paseo CLI（请先安装并启动 paseo daemon）")
        full_args = ([f"--host={self.host}"] if self.host else []) + list(args)
        cmd = wrap_cmd([str(self.binary), *full_args])
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd or None,
                env=scrub_env(os.environ, keep=self.keep_env),
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise ExecutorError(f"paseo 调用失败：{type(exc).__name__}") from exc
        if proc.returncode != 0:
            raise ExecutorError(f"paseo {args[0]} exit={proc.returncode}: {(proc.stderr or proc.stdout)[-300:].strip()}")
        return proc.stdout

    @staticmethod
    def _json(text: str) -> dict[str, Any]:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [-1])
        if start < 0:
            return {}
        try:
            data = json.loads(text[start:])
        except json.JSONDecodeError:
            return {}
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}
        return data if isinstance(data, dict) else {}

    def create(self, call: "PaseoCall") -> dict[str, Any]:
        data = self._json(self._exec(call.argv[1:], cwd=call.cwd))
        return {"id": _dig(data, ("id", "agentId", "agent_id")), "cwd": _dig(data, ("cwd", "worktreePath", "path")), "raw": data}

    def status(self, agent_id: str) -> dict[str, Any]:
        data = self._json(self._exec(["inspect", agent_id, "--json"]))
        return {
            "status": str(_dig(data, ("status", "state")) or "unknown").lower(),
            "cwd": _dig(data, ("cwd", "worktreePath")),
            "actual_cost_usd": float(_dig(data, ("actualCostUsd", "actual_cost_usd", "costUsd")) or 0) or None,
        }

    def stop(self, agent_id: str, delete: bool = False) -> None:
        self._exec(["delete" if delete else "stop", agent_id])


def _dig(data: Any, keys: tuple[str, ...], depth: int = 3) -> str:
    """Find the first of ``keys`` (case-insensitive) in a Paseo JSON blob."""
    if depth < 0 or not isinstance(data, dict):
        return ""
    lowered = {str(k).lower(): v for k, v in data.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if isinstance(value, (str, int, float)) and str(value):
            return str(value)
    for value in data.values():
        if isinstance(value, dict):
            found = _dig(value, keys, depth - 1)
            if found:
                return found
    return ""


# --------------------------------------------------------------------------- guards & calls


@dataclass
class PaseoCall:
    node_id: str
    provider: str
    model: str
    title: str
    prompt: str
    cwd: str
    slug: str
    branch: str
    base: str
    mode: str = ""
    thinking: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    argv: list[str] = field(default_factory=list)
    mcp: list[dict[str, Any]] = field(default_factory=list)
    real_cost_usd: float = 0.0
    tier: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "provider": self.provider,
            "model": self.model,
            "title": self.title,
            "prompt": self.prompt,
            "workspace": {"isolation": "worktree", "cwd": self.cwd, "slug": self.slug},
            "branch": self.branch,
            "base": self.base,
            "mode": self.mode,
            "thinking": self.thinking,
            "notifyOnFinish": True,
            "labels": dict(self.labels),
            "argv": list(self.argv),
            "mcp": list(self.mcp),
            "real_cost_usd": round(self.real_cost_usd, 8),
            "tier": self.tier,
        }


def _exclude_providers(secrets: RuntimeSecrets) -> set[str]:
    raw = str(getattr(secrets, "router_exclude_providers", "claude") or "claude")
    return {p.strip().lower() for p in raw.replace(";", ",").split(",") if p.strip()}


def guard_assignment(a: dict[str, Any], secrets: RuntimeSecrets) -> list[str]:
    """Defence-in-depth re-check of a (possibly hand-edited) assignment."""
    provider = str(a.get("provider") or "").strip().lower()
    model = str(a.get("model") or "").strip().lower()
    reasons: list[str] = []
    if not provider or not model or a.get("feasible") is False:
        return [f"{a.get('node_id')}: 未分配可用 agent"]
    if a.get("host_id"):
        reasons.append(f"{a.get('node_id')}: 远端能力仅支持规划，派发需要远端 worktree 校验")
    if provider in _exclude_providers(secrets):
        reasons.append(f"{a.get('node_id')}: provider `{provider}` 被排除（claude 系只走 antigravity）")
    if "claude" in model and provider != "antigravity":
        reasons.append(f"{a.get('node_id')}: Claude 模型只能经 antigravity 调度，拒绝 {provider}/{model}")
    pool = str(a.get("pool") or "")
    if a.get("type") == "research" and (provider in GOOGLE_COMPUTE_PROVIDERS or pool.startswith(("agy_", "flow", "ai_studio"))):
        reasons.append(f"{a.get('node_id')}: 调研不得使用 Google 算力池（用 gpt-researcher/自有 provider）")
    if str(a.get("mode") or "") in FORBIDDEN_MODES:
        reasons.append(f"{a.get('node_id')}: 禁止的权限模式 {a.get('mode')}")
    return reasons


def build_tiers(a: dict[str, Any], secrets: RuntimeSecrets) -> list[dict[str, Any]]:
    """由廉入奢 chain (≤ MAX_TIERS): chosen agent, then costlier guard-passing alternatives ascending."""
    first = {k: a.get(k) for k in ("provider", "model", "harness", "pool", "profile", "real_cost_usd")}
    tiers = [first]
    seen = {(str(a.get("provider")), str(a.get("model")))}
    base_cost = float(a.get("real_cost_usd") or 0.0)
    alts = [
        alt
        for alt in (a.get("alternatives") or [])
        if isinstance(alt, dict) and float(alt.get("real_cost_usd") or 0.0) > base_cost
    ]
    for alt in sorted(alts, key=lambda x: float(x.get("real_cost_usd") or 0.0)):
        key = (str(alt.get("provider")), str(alt.get("model")))
        probe = {**a, **{k: alt.get(k) for k in ("provider", "model", "pool") if alt.get(k) is not None}}
        if key in seen or alt.get("host_id") or guard_assignment(probe, secrets):
            continue
        seen.add(key)
        tiers.append({k: alt.get(k) for k in first})
        if len(tiers) >= MAX_TIERS:
            break
    return tiers


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "node"


def build_prompt(goal: str, a: dict[str, Any], prior_failure: str = "") -> str:
    parts = [
        f"Overall goal: {goal}",
        f"Your task [{a.get('node_id')}] ({a.get('type')}, difficulty {a.get('difficulty')}): {a.get('title')}",
    ]
    if a.get("allowed_files"):
        parts.append("Allowed files: " + ", ".join(a["allowed_files"]))
    if a.get("acceptance"):
        parts.append("Acceptance (independently verified after you finish):\n" + "\n".join(f"- {x}" for x in a["acceptance"]))
    if prior_failure:
        parts.append("A previous cheaper attempt FAILED verification. Failure summary:\n" + prior_failure)
    parts.append(SUBAGENT_RULES)
    return "\n\n".join(parts)


def build_call(
    goal: str,
    a: dict[str, Any],
    *,
    run_id: str,
    repo: str,
    tier: dict[str, Any] | None = None,
    tier_idx: int = 0,
    base: str = "HEAD",
    retry: int = 0,
    prior_failure: str = "",
) -> PaseoCall:
    tier = tier or a
    provider, model = str(tier.get("provider")), str(tier.get("model"))
    slug = _slug(f"{run_id[-6:]}-{a.get('node_id')}" + (f"-r{retry}" if retry else ""))
    branch = f"bot/{slug}"
    prompt = build_prompt(goal, a, prior_failure)
    mode = str(a.get("mode") or "")
    thinking = str(a.get("thinking") or "")
    if provider.strip().lower() == "pi":
        # Pi has no provider-specific modes; passing --mode fails agent creation.
        mode = ""
    title = f"[{run_id[-6:]}] {a.get('node_id')}: {a.get('title')}"[:80]
    labels = {"fleet_run": run_id, "fleet_node": str(a.get("node_id")), "fleet_tier": str(tier_idx), "notify": "finish"}
    argv = ["paseo", "run", "--no-wait", "--json", "--title", title, "--provider", f"{provider}/{model}"]
    if thinking:
        argv += ["--thinking", thinking]
    if mode:
        argv += ["--mode", mode]
    argv += ["--new-workspace", "worktree", "--worktree-mode", "branch-off", "--worktree-slug", slug,
             "--new-branch", branch, "--base", base]
    for key, value in labels.items():
        argv += ["--label", f"{key}={value}"]
    argv.append(prompt)
    settings: dict[str, Any] = {"systemPrompt": SUBAGENT_RULES}
    if mode:
        settings["modeId"] = mode
    if thinking:
        settings["thinkingOptionId"] = thinking
    mcp = [
        {"tool": "create_workspace", "arguments": {"isolation": "worktree", "mode": "branch-off", "path": repo,
                                                    "baseBranch": base, "branchName": branch, "worktreeSlug": slug,
                                                    "title": title}},
        {"tool": "create_agent", "arguments": {"title": title[:60], "provider": f"{provider}/{model}",
                                                "initialPrompt": prompt, "notifyOnFinish": True, "labels": labels,
                                                "settings": settings, "workspaceId": "<id from create_workspace>"}},
    ]
    return PaseoCall(
        node_id=str(a.get("node_id")), provider=provider, model=model, title=title, prompt=prompt, cwd=repo,
        slug=slug, branch=branch, base=base, mode=mode, thinking=thinking, labels=labels, argv=argv, mcp=mcp,
        real_cost_usd=float(tier.get("real_cost_usd") or 0.0), tier=tier_idx,
    )


# --------------------------------------------------------------------------- gates


def kill_engaged(db: Any, secrets: RuntimeSecrets | None = None) -> bool:
    if secrets is not None and getattr(secrets, "kill_switch", False):
        return True
    try:
        return db is not None and db.get_meta(KILL_KEY, "") == "1"
    except Exception:
        return False


def real_run_blockers(secrets: RuntimeSecrets, db: Any = None) -> list[str]:
    out: list[str] = []
    if not secrets.router_enabled:
        out.append("FLEET_ROUTER_ENABLED=0（需显式设为 1）")
    if str(secrets.autopilot_level).lower() == "auto":
        out.append("FLEET_AUTOPILOT_LEVEL=auto（v1.0 GA 仅开放 assisted；auto 属 v1.1）")
    elif str(secrets.autopilot_level).lower() not in ("assisted", "auto"):
        out.append(f"FLEET_AUTOPILOT_LEVEL={secrets.autopilot_level}（真跑需 assisted）")
    if secrets.executor_dry_run:
        out.append("FLEET_EXECUTOR_DRY_RUN=1（默认干跑；真跑需显式设为 0）")
    if getattr(secrets, "sandbox_required", True) and not getattr(secrets, "sandbox_image", ""):
        out.append("FLEET_SANDBOX_IMAGE 未配置（真跑必须指定受控沙箱镜像）")
    if getattr(secrets, "sandbox_required", True) and not getattr(secrets, "sandbox_paseo_host", ""):
        out.append("FLEET_SANDBOX_PASEO_HOST 未配置（真跑必须指向已容器化的 Paseo daemon）")
    if kill_engaged(db, secrets):
        out.append("kill 开关已开启（先 release）")
    return out


def effective_caps(plan: dict[str, Any], secrets: RuntimeSecrets, total: float | None = None, per_task: float | None = None) -> dict[str, float | None]:
    """Tightest of: caller override, plan router_config, FLEET_COST_CAPS."""
    env = parse_cost_caps(getattr(secrets, "cost_caps", ""))
    rc = plan.get("router_config") or {}
    totals = [v for v in (total, rc.get("cost_cap_usd"), env.get("total_usd")) if v is not None]
    pers = [v for v in (per_task, rc.get("per_task_cap_usd"), env.get("per_task_usd")) if v is not None]
    return {"total_usd": min(totals) if totals else None, "per_task_usd": min(pers) if pers else None}


def check_cost(calls: list[PaseoCall], caps: dict[str, float | None], secrets: RuntimeSecrets) -> list[str]:
    """Budget gate on RealCost (conservative: counts shadow cost of subscription pools too)."""
    out: list[str] = []
    total_cap, per_cap = caps.get("total_usd"), caps.get("per_task_usd")
    if total_cap is None or not math.isfinite(total_cap) or total_cap < 0:
        out.append("未设置总成本上限（FLEET_COST_CAPS total=… 或 --budget），拒绝真跑")
    spent = sum(c.real_cost_usd for c in calls)
    if total_cap is not None and spent > total_cap + 1e-9:
        out.append(f"预计 RealCost ${spent:.4f} 超出总上限 ${total_cap:.2f}")
    if per_cap is not None and (not math.isfinite(per_cap) or per_cap < 0):
        out.append("单任务成本上限必须是有限非负值")
    if any(not math.isfinite(c.real_cost_usd) or c.real_cost_usd < 0 for c in calls):
        out.append("计划成本必须是有限非负值")
    if per_cap is not None:
        for c in calls:
            if c.real_cost_usd > per_cap + 1e-9:
                out.append(f"{c.node_id}: RealCost ${c.real_cost_usd:.4f} 超出单任务上限 ${per_cap:.2f}")
    if len(calls) > secrets.executor_max_agents:
        out.append(f"节点数 {len(calls)} 超出 FLEET_EXECUTOR_MAX_AGENTS={secrets.executor_max_agents}")
    return out


# --------------------------------------------------------------------------- repo / git helpers


def resolve_repo(project: str, ai_hub: Path | None, repo_path: str | Path | None) -> str:
    if repo_path:
        return str(Path(repo_path).expanduser())
    if project and ai_hub is not None:
        try:
            from .worktree import resolve_repo_map

            meta = resolve_repo_map(ai_hub).get(project)
            if meta and meta.get("local_path"):
                return str(Path(meta["local_path"]).expanduser())
        except Exception:
            pass
    return str(Path.cwd())


def _git_out(repo: str | Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    except (subprocess.SubprocessError, OSError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def seal_worktree(wt: str | Path, message: str) -> str:
    """Commit any pending changes (approve_task refuses a dirty worktree); return HEAD sha."""
    if _git_out(wt, ["status", "--porcelain", "--untracked-files=all"]):
        _git_out(wt, ["add", "-A"])
        subprocess.run(
            ["git", "-C", str(wt), "-c", "user.name=QuotaPilot", "-c", "user.email=quotapilot@localhost",
             "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", message],
            capture_output=True, text=True, timeout=60,
        )
    return _git_out(wt, ["rev-parse", "HEAD"])


def _register_delivery(**kwargs: Any) -> dict[str, Any]:
    """Indirection so tests never hit real notifiers; real path = Yellow-Zone approval."""
    from .daemon import register_delivery

    return register_delivery(**kwargs)


# --------------------------------------------------------------------------- run store


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def save_run(db: Any, run: dict[str, Any]) -> None:
    db.set_meta(RUN_PREFIX + run["run_id"], json.dumps(run, ensure_ascii=False))
    try:
        index = json.loads(db.get_meta(INDEX_KEY, "[]") or "[]")
    except json.JSONDecodeError:
        index = []
    if run["run_id"] not in index:
        index = (index + [run["run_id"]])[-50:]
        db.set_meta(INDEX_KEY, json.dumps(index))


def get_run(db: Any, run_id: str) -> dict[str, Any] | None:
    raw = db.get_meta(RUN_PREFIX + run_id, "")
    try:
        data = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        data = None
    return data if isinstance(data, dict) else None


def list_runs(db: Any, limit: int = 10) -> list[dict[str, Any]]:
    try:
        index = json.loads(db.get_meta(INDEX_KEY, "[]") or "[]")
    except json.JSONDecodeError:
        index = []
    runs = [r for r in (get_run(db, rid) for rid in reversed(index[-limit:])) if r]
    return runs


def all_runs(db: Any) -> list[dict[str, Any]]:
    """Enumerate every persisted run, not just the capped UI index."""
    meta_keys = getattr(db, "meta_keys", None)
    if callable(meta_keys):
        run_ids = [key[len(RUN_PREFIX):] for key in meta_keys(RUN_PREFIX)]
        return [r for r in (get_run(db, rid) for rid in run_ids) if r]
    return list_runs(db, limit=10_000)


def run_summary(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run["run_id"], "status": run["status"], "goal": run.get("goal", ""),
        "spent_real_usd": round(run.get("spent_real_usd", 0.0), 6), "agents_launched": run.get("agents_launched", 0),
        "nodes": {nid: {"state": n["state"], "tier": n.get("tier", 0), "agent_id": n.get("agent_id", ""),
                        "branch": n.get("branch", ""), "attempts": len(n.get("attempts", [])),
                        "note": n.get("note", "")} for nid, n in run["nodes"].items()},
    }


# --------------------------------------------------------------------------- dispatch


def _ready(run: dict[str, Any], node: dict[str, Any]) -> bool:
    return all(run["nodes"].get(d, {}).get("state") == "delivered" for d in node["depends_on"])


def _launch(run: dict[str, Any], nid: str, *, client: Any, db: Any, secrets: RuntimeSecrets,
            notifications: list[tuple[str, str]]) -> None:
    node = run["nodes"][nid]
    a = node["assignment"]
    tier_idx = node["tier"]
    tier = node["tiers"][tier_idx]
    cost = float(tier.get("real_cost_usd") or 0.0)
    caps = run["caps"]
    if caps.get("total_usd") is not None and run["spent_real_usd"] + cost > caps["total_usd"] + 1e-9:
        node.update(state="failed", note="budget: total cap would be exceeded")
        return
    if caps.get("per_task_usd") is not None and cost > caps["per_task_usd"] + 1e-9:
        node.update(state="failed", note="budget: per-task cap exceeded")
        return
    if run["agents_launched"] >= secrets.executor_max_agents:
        node.update(state="failed", note="max agents per run reached")
        return
    deps = node["depends_on"]
    if deps:
        parent = run["nodes"][deps[0]]
        base = parent.get("branch") or "HEAD"
        node.setdefault("base_sha", parent.get("head_sha", ""))
    else:
        base = "HEAD"
        node.setdefault("base_sha", _git_out(run["repo_path"], ["rev-parse", "HEAD"]))
    retry = len(node["attempts"])
    if retry and node.get("branch"):
        base = node["branch"]  # continue from the failed (cheaper) attempt's work
    call = build_call(run["goal"], a, run_id=run["run_id"], repo=run["repo_path"], tier=tier, tier_idx=tier_idx,
                      base=base, retry=retry, prior_failure=node.get("last_summary", ""))
    if base == "HEAD" and node.get("base_sha"):
        call.argv[call.argv.index("--base") + 1] = node["base_sha"]
    try:
        created = client.create(call)
    except ExecutorError as exc:
        node.update(state="failed", note=f"launch failed: {exc}")
        return
    run["spent_real_usd"] += cost
    node["charged_cost"] = cost
    run["agents_launched"] += 1
    node.update(state="running", agent_id=created.get("id", ""), worktree=created.get("cwd", ""),
                branch=call.branch, launched_at=_now(), note="")
    record_attempt(db, run, node)
    task_id = node["task_id"]
    fields = dict(status="RUNNING", worktree_path=node["worktree"], branch_name=call.branch,
                  base_sha=node.get("base_sha", ""), cost_summary=f"{call.provider}/{call.model} · RealCost ${cost:.4f} · tier {tier_idx}")
    if db.get_task(task_id):
        db.update_task_fields(task_id, **fields)
    else:
        db.upsert_task({"task_id": task_id, "project": run["project"], "project_repo_path": run["repo_path"],
                        "title": f"[{nid}] {a.get('title')}"[:200], "source_file": "executor",
                        "content_sha256": task_id, "raw_markdown": a.get("title", ""), "pool": str(a.get("pool") or "agy_core"),
                        "zone": "YELLOW", **fields})
    db.add_event(task_id, "EXEC_LAUNCHED", f"{call.provider}/{call.model} agent={node['agent_id']} branch={call.branch}")
    notifications.append(("ROUTE_ASSIGNED", f"{task_id} · {call.provider}/{call.model}"))
    try:  # bot/* branches must never auto-push
        from .worktree import install_redzone_pre_push_hook

        install_redzone_pre_push_hook(Path(run["repo_path"]))
    except Exception:
        pass


def _map_worktree_path(wt: str, secrets: RuntimeSecrets) -> str:
    container_root = str(getattr(secrets, "sandbox_worktree_container_root", "") or "").rstrip("/")
    host_root = str(getattr(secrets, "sandbox_worktree_host_root", "") or "").rstrip("/")
    if wt and container_root and host_root and (wt == container_root or wt.startswith(container_root + "/")):
        return host_root + wt[len(container_root):]
    return wt


def _finalize(run: dict[str, Any], nid: str, agent_status: dict[str, Any], *, db: Any, secrets: RuntimeSecrets,
              ai_hub: Path | None, verify_runner: Any, notifications: list[tuple[str, str]]) -> None:
    node = run["nodes"][nid]
    a = node["assignment"]
    wt = node.get("worktree") or agent_status.get("cwd") or ""
    wt = str(Path(wt).expanduser()) if wt else ""
    wt = _map_worktree_path(wt, secrets)
    node["worktree"] = wt
    actual = agent_status.get("actual_cost_usd")
    if actual is not None:
        try:
            actual_cost = float(actual)
            if math.isfinite(actual_cost):
                previous = float(node.get("charged_cost") or 0.0)
                run["spent_real_usd"] = max(0.0, float(run.get("spent_real_usd") or 0.0) + actual_cost - previous)
                node["charged_cost"] = actual_cost
        except (TypeError, ValueError):
            pass
    read_only = a.get("type") in READ_ONLY_TYPES
    if agent_status.get("status") in ("error", "failed", "stopped"):
        result = VerifyResult(False, "agent ended in error state")
        result.signature = "agent-error"
    else:
        result = verify_worktree(wt, a.get("acceptance") or [], allowed_files=a.get("allowed_files") or [],
                                 read_only=read_only, base_sha=node.get("base_sha", ""),
                                 timeout=secrets.verify_timeout_sec, runner=verify_runner,
                                 keep_env=secrets.executor_keep_env.split(","))
    tier = node["tiers"][node["tier"]]
    history = [Attempt(**h) for h in node["attempts"]]
    history.append(Attempt(round=len(history) + 1, tier=node["tier"], model=f"{tier.get('provider')}/{tier.get('model')}",
                           passed=result.passed, signature=result.signature, reason=result.reason))
    record_attempt(db, run, node, finished_at=_now(), passed=result.passed,
                   actual_cost=agent_status.get("actual_cost_usd"))
    node["attempts"] = [h.__dict__ for h in history]
    task_id = node["task_id"]
    next_cost = 0.0
    if node["tier"] + 1 < len(node["tiers"]):
        next_cost = float(node["tiers"][node["tier"] + 1].get("real_cost_usd") or 0.0)
    cap = run["caps"].get("total_usd")
    budget_ok = cap is None or run["spent_real_usd"] + next_cost <= cap + 1e-9
    decision = decide_next(history, tiers_total=len(node["tiers"]), max_rounds=secrets.verify_max_rounds or DEFAULT_MAX_ROUNDS,
                           budget_ok=budget_ok)
    db.add_event(task_id, "EXEC_VERIFY", f"{result.reason} -> {decision.action}: {decision.reason}")
    if decision.action == "done":
        node["state"] = "delivered"
        node["note"] = result.reason
        if wt and not read_only:
            head = seal_worktree(wt, f"{nid}: {a.get('title')} (QuotaPilot executor)")
            node["head_sha"] = head
            diff = _git_out(wt, ["diff", "--stat", f"{node.get('base_sha') or 'HEAD~1'}..HEAD"])
            _register_delivery(
                db=db, ai_hub=ai_hub or Path(run["repo_path"]), task_id=task_id, worktree_path=wt,
                branch_name=node["branch"], head_sha=head, diff_stat=diff, verify_output=result.log_text(),
                cost_summary=f"{tier.get('provider')}/{tier.get('model')} · tier {node['tier']} · RealCost run ${run['spent_real_usd']:.4f}",
                title=f"[{nid}] {a.get('title')}", project=run["project"],
            )
            db.set_meta(f"approval_verify:{task_id}", json.dumps({
                "head_sha": head,
                "verify_output_sha256": hashlib.sha256(result.log_text().encode()).hexdigest(),
                "signature": result.signature,
            }, ensure_ascii=False))
        else:
            node["head_sha"] = _git_out(wt, ["rev-parse", "HEAD"]) if wt else ""
            # Read-only deliverable: nothing to merge, so no approval card.
            db.update_task_fields(task_id, status="DONE", verify_output=result.log_text())
        return
    notifications.append(("VERIFY_FAILED", f"{task_id} · attempt {len(history)} · {decision.action}"))
    summary = summarize_failure(result, history[:-1])
    node["last_summary"] = summary
    if decision.action == "escalate":
        node["tier"] += 1
        node["state"] = "pending"
        node["note"] = decision.reason
        return
    node.update(state="failed", note=f"{result.reason}; stop: {decision.reason}")
    db.update_task_fields(task_id, status="FAILED", verify_output=summary, revision_note=node["note"][:500])


def advance_run(db: Any, run_id: str, *, secrets: RuntimeSecrets | None = None, client: Any = None,
                ai_hub: Path | None = None, verify_runner: Any = None) -> dict[str, Any]:
    """One scheduler tick: finalize finished agents, launch ready nodes (concurrency-capped)."""
    secrets = secrets or load_secrets()
    notifications: list[tuple[str, str]] = []
    owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    run = get_run(db, run_id)
    if run is None:
        raise KeyError(run_id)
    if run["status"] != "running":
        return run
    if getattr(secrets, "sandbox_required", True) and verify_runner is None:
        verify_runner = make_sandbox_runner(
            getattr(secrets, "sandbox_image", ""),
            allowed_domains=_csv(getattr(secrets, "sandbox_allowed_domains", "")),
            allowed_mcp=_csv(getattr(secrets, "sandbox_allowed_mcp", "")),
            allowed_plugins=_csv(getattr(secrets, "sandbox_allowed_plugins", "")),
        )
    claim_ttl = max(60.0, float(getattr(secrets, "verify_timeout_sec", 600)) * max(1, len(run.get("nodes") or {})) + 120.0)
    if not _claim_run(db, run_id, owner, ttl_sec=claim_ttl):
        return run
    try:
        with _LOCK:
            run = get_run(db, run_id)
            if run is None or run["status"] != "running":
                return run
            client = client or PaseoClient(keep_env=secrets.executor_keep_env, host=getattr(secrets, "sandbox_paseo_host", ""))
            for nid, node in run["nodes"].items():
                if node["state"] == "running":
                    try:
                        st = client.status(node["agent_id"])
                    except ExecutorError:
                        continue
                    if st.get("status") in FINISHED_STATUSES:
                        _finalize(run, nid, st, db=db, secrets=secrets, ai_hub=ai_hub,
                                  verify_runner=verify_runner, notifications=notifications)
            if kill_engaged(db, secrets):
                run["status"] = "killed"
            else:
                running = sum(1 for n in run["nodes"].values() if n["state"] == "running")
                for nid, node in run["nodes"].items():
                    if running >= max(1, secrets.max_concurrency):
                        break
                    if node["state"] == "pending" and _ready(run, node):
                        _launch(run, nid, client=client, db=db, secrets=secrets, notifications=notifications)
                        running += node["state"] == "running"
                for nid, node in run["nodes"].items():  # dependents of failed nodes can never run
                    if node["state"] == "pending" and any(run["nodes"][d]["state"] in ("failed", "killed") for d in node["depends_on"]):
                        node.update(state="failed", note="upstream dependency failed")
                states = {n["state"] for n in run["nodes"].values()}
                if states <= {"delivered"}:
                    run["status"] = "done"
                elif not states & {"pending", "running"}:
                    run["status"] = "failed"
                save_run(db, run)
                if run["status"] in ("done", "failed", "killed", "killed_pending_stop"):
                    record_budget_actual(db, run_id, float(run.get("spent_real_usd") or 0.0))
    finally:
        _release_claim(db, run_id, owner)
    for event, body in notifications:
        notify_event(secrets, event, body)
    return run


def dispatch(
    plan: dict[str, Any],
    *,
    db: Any = None,
    ai_hub: Path | None = None,
    secrets: RuntimeSecrets | None = None,
    dry_run: bool = True,
    repo_path: str | Path | None = None,
    client: Any = None,
    cost_cap_usd: float | None = None,
    per_task_cap_usd: float | None = None,
    schedule_name: str | None = None,
    wait: bool = False,
    wait_timeout: float = 1800.0,
    poll_sec: float = 15.0,
    verify_runner: Any = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Dry-run by default: returns the Paseo calls; real run only when every gate is open."""
    secrets = secrets or load_secrets()
    goal = str(plan.get("goal") or "")
    project = str(plan.get("project") or "")
    repo = resolve_repo(project, ai_hub, repo_path)
    run_id = "run-" + time.strftime("%y%m%d%H%M") + "-" + uuid.uuid4().hex[:4]
    assigns = [a for a in (plan.get("assignments") or []) if isinstance(a, dict)]
    warnings: list[str] = []
    problems: list[str] = []
    if not plan.get("ok", True) or plan.get("unassigned"):
        problems.append("计划不完整（存在未分配节点），拒绝派发")
    if not assigns:
        problems.append("计划没有可派发的分工")
    for a in assigns:
        problems.extend(guard_assignment(a, secrets))

    waves = {nid: i for i, w in enumerate(plan.get("waves") or []) for nid in w}
    assigns.sort(key=lambda a: waves.get(str(a.get("node_id")), 0))
    calls: list[PaseoCall] = []
    branch_of: dict[str, str] = {}
    for a in assigns:
        deps = list(a.get("depends_on") or [])
        base = f"<head of {branch_of[deps[0]]}>" if deps and deps[0] in branch_of else "HEAD"
        if len(deps) > 1:
            warnings.append(f"{a.get('node_id')}: 多依赖节点仅基于 {deps[0]} 分支，其余依赖需人工合并后再跑")
        call = build_call(goal, a, run_id=run_id, repo=repo, tier_idx=0, base=base)
        branch_of[call.node_id] = call.branch
        calls.append(call)

    caps = effective_caps(plan, secrets, cost_cap_usd, per_task_cap_usd)
    cost_problems = check_cost(calls, caps, secrets)
    blockers = real_run_blockers(secrets, db)
    result: dict[str, Any] = {
        "ok": not problems, "dry_run": dry_run, "executed": False, "run_id": "" if dry_run else run_id,
        "goal": goal, "project": project, "repo_path": repo,
        "calls": [c.to_dict() for c in calls],
        "est_real_cost_usd": round(sum(c.real_cost_usd for c in calls), 8),
        "caps": caps, "problems": problems, "cost_problems": cost_problems,
        "real_run_blockers": blockers, "warnings": warnings,
        "human_merge_required": True,
        "sandbox_required": bool(getattr(secrets, "sandbox_required", True)),
        "sandbox_image": getattr(secrets, "sandbox_image", ""),
        "sandbox_paseo_host": getattr(secrets, "sandbox_paseo_host", ""),
    }
    if dry_run:
        result["message"] = (f"干跑：将向 Paseo 发出 {len(calls)} 次 create_agent（未创建任何 agent）；"
                             + ("真跑被阻：" + "；".join(blockers + cost_problems) if blockers or cost_problems else "真跑闸门已全部满足（需显式 --run）"))
        return result
    # ---- real run: every gate must be open
    reasons = problems + blockers + cost_problems
    if reasons:
        result.update(ok=False, message="拒绝真跑：" + "；".join(reasons))
        return result
    if db is None:
        result.update(ok=False, message="拒绝真跑：缺少 DB（需要登记运行与审批）")
        return result
    global_cap = parse_cost_caps(secrets.cost_caps).get("total_usd")
    reserved_ok, reserved_msg = reserve_budget(db, run_id, sum(c.real_cost_usd for c in calls), global_cap)
    if not reserved_ok:
        result.update(ok=False, message="拒绝真跑：" + reserved_msg)
        return result
    if verify_runner is None and getattr(secrets, "sandbox_required", True):
        verify_runner = make_sandbox_runner(
            getattr(secrets, "sandbox_image", ""),
            allowed_domains=_csv(getattr(secrets, "sandbox_allowed_domains", "")),
            allowed_mcp=_csv(getattr(secrets, "sandbox_allowed_mcp", "")),
            allowed_plugins=_csv(getattr(secrets, "sandbox_allowed_plugins", "")),
        )
    nodes: dict[str, Any] = {}
    for a in assigns:
        nid = str(a.get("node_id"))
        nodes[nid] = {"assignment": a, "state": "pending", "depends_on": [d for d in (a.get("depends_on") or []) if d in {str(x.get("node_id")) for x in assigns}],
                      "tiers": build_tiers(a, secrets), "tier": 0, "attempts": [], "agent_id": "", "worktree": "",
                      "branch": "", "task_id": f"exec-{run_id[-9:]}-{_slug(nid)}", "last_summary": "", "note": ""}
    run = {"run_id": run_id, "goal": goal, "project": project or Path(repo).name, "repo_path": repo, "status": "running",
           "created_at": _now(), "caps": caps, "spent_real_usd": 0.0, "agents_launched": 0, "nodes": nodes}
    with _LOCK:
        with db._connect() as conn:
            conn.execute("INSERT INTO projects_goal VALUES (?, ?, ?, ?)",
                         (run_id, run["project"], goal, run["created_at"]))
            conn.execute("INSERT INTO task_graph VALUES (?, ?)",
                         (run_id, json.dumps(plan.get("dag") or {}, ensure_ascii=False)))
            conn.executemany("INSERT INTO assignments VALUES (?, ?, ?)", [
                (run_id, nid, json.dumps(node["assignment"], ensure_ascii=False))
                for nid, node in nodes.items()
            ])
        save_run(db, run)
        if schedule_name:
            with db._connect() as conn:
                conn.execute("UPDATE fleet_schedules SET run_id = ? WHERE name = ?", (run_id, schedule_name))
    db.add_event(run_id, "EXEC_RUN_START", f"{goal[:120]} | nodes={len(nodes)} | caps={caps}")
    client = client or PaseoClient(keep_env=secrets.executor_keep_env, host=getattr(secrets, "sandbox_paseo_host", ""))
    deadline = time.monotonic() + wait_timeout
    while True:
        run = advance_run(db, run_id, secrets=secrets, client=client, ai_hub=ai_hub, verify_runner=verify_runner)
        if not wait or run["status"] != "running" or time.monotonic() >= deadline:
            break
        sleep(poll_sec)
    result.update(executed=True, run=run_summary(run), message=f"已真跑：{run_id} 状态 {run['status']}；合并 main 仍需人工批准")
    return result


# --------------------------------------------------------------------------- kill switch


def engage_kill(db: Any, *, client: Any = None, secrets: RuntimeSecrets | None = None, hard: bool = False) -> dict[str, Any]:
    """Block new launches, then reconcile every persisted active session.

    A failed stop is never reported as killed: the node stays in
    ``stop_unconfirmed`` so a human/operator can retry after inspection.
    """
    secrets = secrets or load_secrets()
    with _LOCK:
        db.set_meta(KILL_KEY, "1")
        stopped: list[str] = []
        errors: list[str] = []
        unconfirmed: list[str] = []
        client = client or PaseoClient(keep_env=secrets.executor_keep_env, host=getattr(secrets, "sandbox_paseo_host", ""))
        for run in all_runs(db):
            if run["status"] not in ("running", "killed_pending_stop"):
                continue
            has_unconfirmed = False
            for nid, node in run["nodes"].items():
                if node["state"] == "running" and node.get("agent_id"):
                    agent_id = node["agent_id"]
                    try:
                        client.stop(agent_id, delete=hard)
                        stopped.append(agent_id)
                        node.update(state="killed", note="killed by kill switch")
                    except ExecutorError as exc:
                        errors.append(f"{agent_id}: {exc}")
                        unconfirmed.append(agent_id)
                        has_unconfirmed = True
                        node.update(state="stop_unconfirmed", note=f"kill stop failed: {exc}")
                    if db.get_task(node["task_id"]):
                        db.update_task_fields(node["task_id"], status="FAILED", revision_note=node["note"][:500])
                elif node["state"] == "stop_unconfirmed" and node.get("agent_id"):
                    agent_id = node["agent_id"]
                    try:
                        client.stop(agent_id, delete=hard)
                        stopped.append(agent_id)
                        node.update(state="killed", note="killed by kill switch (retry)")
                    except ExecutorError as exc:
                        errors.append(f"{agent_id}: {exc}")
                        unconfirmed.append(agent_id)
                        has_unconfirmed = True
                        node.update(state="stop_unconfirmed", note=f"kill stop failed: {exc}")
                elif node["state"] == "pending":
                    node.update(state="killed", note="killed by kill switch")
            run["status"] = "killed_pending_stop" if has_unconfirmed else "killed"
            save_run(db, run)
        db.add_event(
            "executor",
            "KILL_SWITCH",
            f"stopped={len(stopped)} unconfirmed={len(unconfirmed)} hard={hard} errors={len(errors)}",
        )
    return {
        "ok": not errors,
        "killed_agents": stopped,
        "unconfirmed_agents": unconfirmed,
        "errors": errors,
        "kill_switch": True,
        "message": (
            f"kill 已触发：停止 {len(stopped)} 个 agent；"
            f"未确认停止 {len(unconfirmed)} 个（保留可重试）；新派发已被阻断"
        ),
    }


def release_kill(db: Any) -> dict[str, Any]:
    db.set_meta(KILL_KEY, "")
    db.add_event("executor", "KILL_RELEASED", "kill switch released by human")
    return {"ok": True, "kill_switch": False, "message": "kill 开关已解除（仅允许新派发；请先对账未确认停止的会话）"}


def executor_status(db: Any, secrets: RuntimeSecrets | None = None) -> dict[str, Any]:
    secrets = secrets or load_secrets()
    return {
        "kill_switch": kill_engaged(db, secrets),
        "dry_run_default": True,
        "executor_dry_run": secrets.executor_dry_run,
        "real_run_blockers": real_run_blockers(secrets, db),
        "runs": [run_summary(r) for r in list_runs(db, limit=5)],
    }
