"""Quota-aware schedule definitions and guarded execution ticks."""

from __future__ import annotations

import fcntl
import json
import re
import shlex
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .db import now_iso
from .executor import PaseoClient, advance_run, dispatch, get_run, real_run_blockers
from .planner import build_plan
from .router import DEFAULT_PROTECT_POOLS, build_pool_states


def list_schedules(db):
    with db._connect() as conn:
        return [json.loads(row[0]) for row in conn.execute(
            "SELECT definition FROM fleet_schedules ORDER BY name"
        )]


def add_schedule(db, name, goal, *, repo, timezone="UTC", window="00-06",
                 cron=None, trigger=None, client=None):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) or not goal.strip():
        raise ValueError("需要有效名称和非空目标")
    ZoneInfo(timezone)
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3])-(?:[01][0-9]|2[0-3])", window):
        raise ValueError("窗口格式应为 HH-HH（00 至 23，跨午夜可用）")
    if trigger and (not cron or len(cron.split()) != 5):
        raise ValueError("Paseo 触发器需要五字段 --cron")
    repo = str(Path(repo).expanduser().resolve())
    entry = dict(name=name, goal=goal, repo=repo, timezone=timezone, window=window,
                 cron=cron, trigger=trigger)
    with db._connect() as conn:
        conn.execute("INSERT INTO fleet_schedules (name, definition) VALUES (?, ?)",
                     (name, json.dumps(entry, ensure_ascii=False)))
    if trigger:
        bin_path = Path(__file__).resolve().parents[1] / "bin" / "fleet"
        command = shlex.join([str(bin_path), "schedule", "run", name])
        prompt = f"Execute this command once and report its output. Keep the default dry-run.\n{command}"
        args = [trigger, "create", "--name", f"quotapilot-{name}", "--cron", cron,
                "--timezone", timezone, "--json"]
        if trigger == "schedule":
            args += ["--provider", "codex", "--mode", "auto", "--cwd", repo]
        try:
            (client or PaseoClient())._exec([*args, prompt], cwd=repo)
        except Exception:
            with db._connect() as conn:
                conn.execute("DELETE FROM fleet_schedules WHERE name = ?", (name,))
            raise
    return entry


def _in_window(entry, now):
    start, end = map(int, entry["window"].split("-"))
    hour = now.astimezone(ZoneInfo(entry["timezone"])).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def run_schedule(db, name, *, secrets, ai_hub, dry_run=True, offline=False,
                 now=None, client=None):
    with db._connect() as conn:
        row = conn.execute("SELECT * FROM fleet_schedules WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise ValueError(f"找不到计划 {name}")
    entry = json.loads(row["definition"])
    now = now or datetime.now().astimezone()
    reasons = []
    if not _in_window(entry, now):
        reasons.append(f'当前时间在非高峰窗口 {entry["window"]} {entry["timezone"]} 之外')
    if offline and not dry_run:
        reasons.append("真跑需要实时配额检查")
    if not dry_run:
        reasons.extend(real_run_blockers(secrets, db))
    if reasons and not dry_run:
        return dict(ok=False, executed=False, dry_run=False, schedule=name, schedule_blockers=reasons)

    pools = []
    if not offline:
        from .telemetry import collect_cockpit_snapshot

        pools = collect_cockpit_snapshot(db, ai_hub, force=True, privacy=True).get("pools") or []
        with db._connect() as conn:
            conn.execute("INSERT INTO quota_snapshots (created_at, pools_json) VALUES (?, ?)",
                         (now_iso(), json.dumps(pools, ensure_ascii=False)))
    plan = build_plan(entry["goal"], project=Path(entry["repo"]).name, db=db, ai_hub=ai_hub,
                      secrets=secrets, pools=pools).to_dict()
    if dry_run:
        if not offline:
            reasons.extend(_quota_blockers(plan["assignments"], pools))
        result = dispatch(plan, db=db, secrets=secrets, repo_path=entry["repo"])
        return {**result, "schedule": name, "schedule_blockers": reasons}

    lock_path = db.db_path.with_suffix(".schedule.lock")
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(ok=False, executed=False, schedule_blockers=["已有调度正在执行"])
        with db._connect() as conn:
            active = conn.execute(
                "SELECT name, run_id FROM fleet_schedules WHERE run_id IS NOT NULL"
            ).fetchall()
        for saved in active:
            run = get_run(db, saved["run_id"])
            if not run or run["status"] != "running":
                continue
            if saved["name"] != name:
                return dict(ok=False, executed=False, schedule_blockers=["另一个调度仍有运行中的任务"])
            reasons = _quota_blockers(
                [tier for node in run["nodes"].values() if node["state"] in ("pending", "running")
                 for tier in node["tiers"][node["tier"]:]], pools
            )
            if reasons:
                return dict(ok=False, executed=False, schedule_blockers=reasons)
            run = advance_run(db, run["run_id"], secrets=secrets, ai_hub=ai_hub, client=client)
            return dict(ok=True, executed=True, schedule=name, run_id=run["run_id"], status=run["status"])

        reasons = _quota_blockers(plan["assignments"], pools)
        if reasons:
            return dict(ok=False, executed=False, schedule_blockers=reasons)
        plan["assignments"] = [
            {**assignment, "alternatives": [
                alt for alt in (assignment.get("alternatives") or [])
                if not _quota_blockers([alt], pools)
            ]}
            for assignment in plan["assignments"]
        ]
        result = dispatch(plan, db=db, secrets=secrets, ai_hub=ai_hub, dry_run=False,
                          repo_path=entry["repo"], client=client, schedule_name=name)
        return {**result, "schedule": name}


def _quota_blockers(assignments, pools):
    states = build_pool_states(pools)
    selected = {a.get("pool") for a in assignments}
    return [
        f"{pool} 配额未知、耗尽或低于保护阈值"
        for pool in sorted(selected & (states.keys() | DEFAULT_PROTECT_POOLS))
        if pool not in states or states[pool].pct is None or states[pool].pct <= 0 or states[pool].protected
    ]
