#!/usr/bin/env python3
"""QuotaPilot (QuotaPilot) CLI implementation."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from fleet_hub.approval_md import render_approval_center
from fleet_hub.bridges import collect_bridge_statuses, create_paseo_pair_link, run_wakeup_trigger
from fleet_hub.config import detect_ai_hub, load_secrets
from fleet_hub.daemon import register_delivery, run_daemon, scan_once
from fleet_hub.db import FleetDB
from fleet_hub.mausbot_bridge import (
    apply_ultra_team,
    create_mausbot_pair_link,
    manage_mausbot_service,
    rebalance_openmausbot_models,
)
from fleet_hub.notifier import send_test_message
from fleet_hub.release_gate import evaluate_release_gate, render_release_gate
from fleet_hub.sandbox_verify import verify_sandbox_environment
from fleet_hub.service_manager import init_workspace, manage_service
from fleet_hub.telemetry import collect_cockpit_snapshot, invalidate_telemetry_cache, sync_gcp_credits_live
from fleet_hub.worktree import approve_task, create_isolated_worktree, request_revision, resolve_repo_map


def cmd_scan(_args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    res = scan_once(db, ai_hub)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    secrets = load_secrets()
    repos = resolve_repo_map(ai_hub)
    tasks = db.list_tasks(limit=30)
    snap = collect_cockpit_snapshot(db, ai_hub, force=True, privacy=True if getattr(args, "privacy", False) else None)

    if getattr(args, "json", False):
        print(json.dumps({"repos": len(repos), "tasks": tasks, **snap}, ensure_ascii=False, indent=2))
        return 0

    print(f"AI-Projects Hub : {ai_hub}")
    print(f"Linked Repos    : {len(repos)}")
    print(f"Triage Engine   : {'Paid Gemini API (' + secrets.gemini_triage_model + ')' if secrets.paid_api_enabled else 'Zero-Token Rules'}")
    print(f"Notifier        : {'Apprise (' + str(len(secrets.all_notify_urls())) + ' channel)' if secrets.notify_enabled else 'Not configured'}")
    print(f"Cockpit URL     : http://127.0.0.1:{secrets.fleet_port}")
    print("\n--- Open-Source Wheels ---")
    for b in snap["bridges"]:
        print(f"  {b['id']:15s}: {b['status']} | {b['detail']}")
        if b.get("bots"):
            for bot in b["bots"]:
                inst = bot.get("instance") or ""
                mod = bot.get("model") or ""
                m_str = f"{inst}/{mod}" if inst and mod else (mod or "default")
                print(f"    - {bot.get('name'):20s} -> {m_str:28s} [{bot.get('activity', 'idle')}]")
    print("\n--- Burn Advisor ---")
    for a in snap["advisor"]:
        print(f"  [{a['severity']}] {a['title']}")
    routing = snap.get("routing") or {}
    if routing:
        print(f"\n--- Routing Verdict ({routing.get('mode', '-')}) ---")
        print(f"  Coding : {routing.get('recommended_coding_model')} | Triage: {routing.get('recommended_triage_model')}")
        print(f"  Note   : {routing.get('headline_zh')}")
    print("\n--- Quota Pools (Live Telemetry) ---")
    for p in snap["pools"]:
        print(f"  {p['pool']:20s}: {p['primary']} | {p['badge']} ({p['detail']})")
    print("\n--- Tasks ---")
    if not tasks:
        print("  (none)")
    for t in tasks:
        print(f"  [{t['status']}] {t['task_id']} | {t['project']} | {t['title']} | wt={t['worktree_path'] or '-'}")
    return 0


def cmd_refresh_telemetry(_args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    snap = collect_cockpit_snapshot(db, ai_hub, force=True)
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    secrets = load_secrets()
    bridges = collect_bridge_statuses(secrets, force=True)
    print(json.dumps({"ai_hub": str(detect_ai_hub()), "bridges": bridges}, ensure_ascii=False, indent=2))
    return 0


def cmd_wakeup(_args: argparse.Namespace) -> int:
    ok, msg = run_wakeup_trigger()
    print(msg)
    return 0 if ok else 1


def cmd_create_worktree(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    repos = resolve_repo_map(ai_hub)
    if args.project not in repos:
        print(f"Unknown project: {args.project}", file=sys.stderr)
        return 1
    repo_path = Path(repos[args.project]["local_path"])
    wt_path, branch, base_sha = create_isolated_worktree(repo_path, ai_hub, args.project, args.slug, args.base)
    if args.task_id and db.get_task(args.task_id):
        db.update_task_fields(
            args.task_id,
            status="RUNNING",
            worktree_path=str(wt_path),
            branch_name=branch,
            base_sha=base_sha,
        )
        db.add_event(args.task_id, "WORKTREE_CREATED", f"{branch} @ {wt_path}")
    print(json.dumps({"worktree_path": str(wt_path), "branch": branch, "base_sha": base_sha}, ensure_ascii=False))
    return 0


def cmd_register_delivery(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    diff_stat = Path(args.diff_file).read_text(encoding="utf-8") if args.diff_file else args.diff_stat
    verify_out = Path(args.verify_file).read_text(encoding="utf-8") if args.verify_file else args.verify_output
    task = register_delivery(
        db=db,
        ai_hub=ai_hub,
        task_id=args.task_id,
        worktree_path=args.worktree,
        branch_name=args.branch,
        head_sha=args.head_sha,
        diff_stat=diff_stat,
        verify_output=verify_out,
        cost_summary=args.cost,
        title=args.title,
        project=args.project,
    )
    db.set_meta(
        f"approval_verify:{args.task_id}",
        json.dumps({"head_sha": args.head_sha,
                    "verify_output_sha256": hashlib.sha256(verify_out.encode()).hexdigest(),
                    "signature": "cli-register"}),
    )
    print(json.dumps({"ok": True, "task_id": task["task_id"], "status": task["status"]}, ensure_ascii=False))
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    secrets = load_secrets()
    ok, msg = approve_task(db, ai_hub, args.task_id, actor="cli")
    render_approval_center(db, ai_hub, secrets)
    print(msg)
    return 0 if ok else 1


def cmd_revise(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    secrets = load_secrets()
    ok, msg = request_revision(db, args.task_id, args.note)
    render_approval_center(db, ai_hub, secrets)
    print(msg)
    return 0 if ok else 1


def cmd_notify_test(_args: argparse.Namespace) -> int:
    ok, msg = send_test_message(load_secrets())
    print(msg)
    return 0 if ok else 1


def cmd_daemon(_args: argparse.Namespace) -> int:
    run_daemon()
    return 0


def cmd_init(_args: argparse.Namespace) -> int:
    for line in init_workspace():
        print(f"✓ {line}")
    return 0


def cmd_sandbox(args: argparse.Namespace) -> int:
    secrets = load_secrets()
    result = verify_sandbox_environment(secrets)
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Sandbox preflight: {'OK' if result['ok'] else 'BLOCKED'}")
        for check in result["checks"]:
            print(f"  [{'ok' if check['ok'] else 'FAIL'}] {check['name']}: {check['detail']}")
        print(f"  note: {result['note']}")
    return 0 if result["ok"] else 1


def cmd_release_gate(args: argparse.Namespace) -> int:
    result = evaluate_release_gate(secrets=load_secrets())
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_release_gate(result))
    return 0 if result["ok"] else 1


def cmd_service(args: argparse.Namespace) -> int:
    ok, msg = manage_service(args.action)
    print(msg)
    return 0 if ok else 1


def cmd_sync_gcp(_args: argparse.Namespace) -> int:
    ok, msg, parsed = sync_gcp_credits_live(FleetDB(), login_mode=False)
    print(json.dumps({"ok": ok, "message": msg, "data": parsed}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_gcp_login(_args: argparse.Namespace) -> int:
    ok, msg, _ = sync_gcp_credits_live(FleetDB(), login_mode=True)
    print(msg)
    return 0 if ok else 1


def _fmt_plan_text(plan: dict) -> str:
    lines: list[str] = []
    lines.append(f"目标        : {plan.get('goal', '')}")
    intake = plan.get("intake") or {}
    if intake:
        lines.append(f"类型 / 风险 : {intake.get('task_kind', '')} / {intake.get('risk', '')}")
    lines.append("模式        : 仅建议（suggest）— 不执行，不派发任何 Agent；合并 main 须人类审批")
    lines.append(f"能力来源    : {plan.get('capability_source', '')}")
    lines.append("")
    waves = plan.get("waves") or []
    wave_of = {nid: i + 1 for i, w in enumerate(waves) for nid in w}
    for a in plan.get("assignments") or []:
        who = f"{a.get('provider')}/{a.get('model')}" if a.get("provider") else "(未分配)"
        deps = ",".join(a.get("depends_on") or []) or "-"
        lines.append(
            f"[W{wave_of.get(a.get('node_id'), '?')}] {a.get('node_id'):<16s} {a.get('type'):<15s} -> {who:<36s} "
            f"{a.get('mode', '')}/{a.get('thinking', '')}  RealCost ${a.get('real_cost_usd', 0):.4f}  deps={deps}"
        )
        if a.get("why_zh"):
            lines.append(f"      为什么: {a['why_zh']}")
    lines.append("")
    budget = plan.get("budget") or {}
    pct = budget.get("pct_used")
    cap = budget.get("cap_usd")
    lines.append(
        f"RealCost 合计 ${plan.get('est_cost', 0):.4f} · 预计现金 ${plan.get('est_cash_usd', 0):.4f} · "
        f"影子成本 ${plan.get('est_cost_shadow', 0):.4f}"
        + (f" · 预算 ${cap:.2f}（已用 {pct}%）" if cap is not None and pct is not None else "")
    )
    for w in plan.get("warnings") or []:
        lines.append(f"  ! {w}")
    if plan.get("unassigned"):
        lines.append(f"  未分配节点: {', '.join(plan['unassigned'])}")
    lines.append(plan.get("message", ""))
    return "\n".join(lines)


def cmd_value(args: argparse.Namespace) -> int:
    from fleet_hub.notifier import notify_event
    from fleet_hub.value_ledger import monthly_report, render_markdown

    try:
        report = monthly_report(FleetDB(), args.month)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    markdown = render_markdown(report)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else markdown)
    notify_event(load_secrets(), "ROI_REPORT", markdown)
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    from sqlite3 import IntegrityError
    from zoneinfo import ZoneInfoNotFoundError

    from fleet_hub.executor import ExecutorError
    from fleet_hub.scheduler import add_schedule, list_schedules, run_schedule

    db = FleetDB()
    try:
        if args.schedule_action == "ls":
            output = list_schedules(db)
        elif args.schedule_action == "add":
            output = add_schedule(db, args.name, args.goal, repo=args.repo, timezone=args.timezone,
                                  window=args.window, cron=args.cron, trigger=args.trigger)
        else:
            output = run_schedule(db, args.name, secrets=load_secrets(), ai_hub=detect_ai_hub(),
                                  dry_run=not args.run, offline=args.offline)
    except (ValueError, ZoneInfoNotFoundError, IntegrityError, ExecutorError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 2 if isinstance(output, dict) and output.get("ok") is False else 0


def cmd_plan(args: argparse.Namespace) -> int:
    """Advisory orchestration plan (Phase A): never executes anything."""
    from fleet_hub.planner import build_plan, persist_plan

    goal = (args.goal or "").strip()
    graph_override = None
    if args.graph:
        try:
            graph_override = json.loads(Path(args.graph).expanduser().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"无法读取 --graph 文件：{exc}", file=sys.stderr)
            return 2
    overrides: dict[str, str] = {}
    for item in args.override or []:
        if "=" not in item or "/" not in item.split("=", 1)[1]:
            print(f"--override 格式应为 node=provider/model，收到：{item}", file=sys.stderr)
            return 2
        node_id, target = item.split("=", 1)
        overrides[node_id.strip()] = target.strip()
    if not goal and not graph_override:
        print("目标不能为空：pro plan \"<goal>\" [--json]", file=sys.stderr)
        return 2

    ai_hub = detect_ai_hub()
    db = FleetDB()
    runtime = load_secrets()
    try:
        res = build_plan(
            goal=goal,
            project=args.project or "",
            db=db,
            ai_hub=ai_hub,
            secrets=runtime,
            pools=[] if args.offline else None,
            max_nodes=max(1, min(20, args.max_nodes)),
            graph_override=graph_override,
            model_overrides=overrides or None,
            cost_cap_usd=args.budget,
            per_task_cap_usd=args.per_task_budget,
        )
    except ValueError as exc:
        print(f"规划失败：{exc}", file=sys.stderr)
        return 2
    payload = res.to_dict()
    if res.ok and not args.no_save:
        persist_plan(db, res, secrets=runtime)
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(_fmt_plan_text(payload))
    return 0 if res.ok else 1


def cmd_dispatch(args: argparse.Namespace) -> int:
    """Phase B: dispatch a plan to Paseo.  DRY-RUN by default; ``--run`` is the only way to execute."""
    from fleet_hub import executor as ex
    from fleet_hub.planner import build_plan, load_last_plan

    db = FleetDB()
    secrets = load_secrets()
    as_json = getattr(args, "json", False)

    def emit(payload: dict, text: str) -> None:
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else text)

    if args.kill:
        res = ex.engage_kill(db, secrets=secrets, hard=args.hard)
        emit(res, res["message"])
        return 0 if res["ok"] else 1
    if args.release_kill:
        res = ex.release_kill(db)
        emit(res, res["message"])
        return 0
    if args.status:
        st = ex.executor_status(db, secrets)
        lines = [f"kill 开关: {'ON' if st['kill_switch'] else 'off'} · 默认干跑: {st['executor_dry_run']}"]
        lines += [f"  真跑被阻: {b}" for b in st["real_run_blockers"]]
        lines += [f"  {r['run_id']} [{r['status']}] ${r['spent_real_usd']:.4f} " + ", ".join(f"{k}:{v['state']}" for k, v in r["nodes"].items()) for r in st["runs"]]
        emit(st, "\n".join(lines))
        return 0
    if args.advance:
        try:
            run = ex.advance_run(db, args.advance, secrets=secrets, ai_hub=detect_ai_hub())
        except KeyError:
            print(f"未知运行 {args.advance}", file=sys.stderr)
            return 2
        summary = ex.run_summary(run)
        emit(summary, f"{run['run_id']} -> {run['status']}\n" + "\n".join(f"  {k}: {v['state']} {v['note']}" for k, v in summary["nodes"].items()))
        return 0 if run["status"] != "failed" else 1

    if args.plan_file:
        try:
            plan = json.loads(Path(args.plan_file).expanduser().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"无法读取 --plan-file：{exc}", file=sys.stderr)
            return 2
    elif (args.goal or "").strip():
        plan = build_plan(
            goal=args.goal.strip(), project=args.project or "", db=db, ai_hub=detect_ai_hub(), secrets=secrets,
            pools=[] if args.offline else None, cost_cap_usd=args.budget, per_task_cap_usd=args.per_task_budget,
        ).to_dict()
    else:
        plan = load_last_plan(db)
        if not plan:
            print("没有可派发的计划：先 `pro plan \"<goal>\"`，或传入目标 / --plan-file", file=sys.stderr)
            return 2

    res = ex.dispatch(
        plan, db=db, ai_hub=detect_ai_hub(), secrets=secrets, dry_run=not args.run, repo_path=args.repo or None,
        cost_cap_usd=args.budget, per_task_cap_usd=args.per_task_budget, wait=args.wait,
        wait_timeout=args.wait_timeout,
    )
    lines = [res.get("message", "")]
    for c in res["calls"]:
        lines.append(f"  [{c['node_id']}] {c['provider']}/{c['model']} · branch {c['branch']} · base {c['base']} · RealCost ${c['real_cost_usd']:.4f}")
        lines.append("      $ " + " ".join(a if " " not in a and len(a) < 60 else repr(a[:50] + "…") for a in c["argv"][:-1]) + " <prompt>")
    for key in ("problems", "cost_problems", "warnings"):
        lines += [f"  ! {x}" for x in res.get(key) or []]
    emit(res, "\n".join(lines))
    return 0 if res.get("ok") else 1


def cmd_research(args: argparse.Namespace) -> int:
    from fleet_hub.deep_research import run_research

    db = FleetDB()
    secrets = load_secrets()
    out = Path(args.out).expanduser() if args.out else None
    res = run_research(
        db,
        args.query,
        secrets,
        out_dir=out,
        report_source=args.source,
        backend=(args.backend or None),
    )
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "ok": res.ok,
                    "message": res.message,
                    "backend": res.backend,
                    "report_path": res.report_path,
                    "citations": res.citations,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(res.message)
        if res.report_path:
            print("报告:", res.report_path)
        if res.citations:
            print("引用:", len(res.citations))
    return 0 if res.ok else 1


def cmd_maus(args: argparse.Namespace) -> int:
    secrets = load_secrets()
    if args.action == "apply-team":
        ok, msg = apply_ultra_team(secrets)
    elif args.action == "pair":
        ok, msg, _pair_url = create_mausbot_pair_link(secrets)
    else:
        ok, msg = manage_mausbot_service(args.action)
    print(msg)
    return 0 if ok else 1


def cmd_paseo_pair(_args: argparse.Namespace) -> int:
    secrets = load_secrets()
    ok, msg, pair_url = create_paseo_pair_link(secrets)
    print(pair_url or msg)
    return 0 if ok else 1


def cmd_rebalance(args: argparse.Namespace) -> int:
    ai_hub = detect_ai_hub()
    db = FleetDB()
    secrets = load_secrets()
    snap = collect_cockpit_snapshot(db, ai_hub, force=True)
    ok, msg, changes = rebalance_openmausbot_models(
        secrets,
        snap.get("routing") or {},
        dry_run=bool(getattr(args, "dry_run", False)),
        include_other_engines=bool(getattr(args, "include_other_engines", False)),
    )
    if not getattr(args, "dry_run", False):
        invalidate_telemetry_cache()
    if getattr(args, "json", False):
        print(json.dumps({"ok": ok, "message": msg, "routing": snap.get("routing"), "changes": changes}, ensure_ascii=False, indent=2))
    else:
        print(msg)
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="pro", description="QuotaPilot v1.0 GA (package 2.4.0)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan AI-Projects once")
    p_scan.add_argument("--once", action="store_true", help="Run a single scan")
    p_scan.set_defaults(func=cmd_scan)

    p_status = sub.add_parser("status", help="Show pools, burn advisor, wheels, and tasks")
    p_status.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_status.add_argument("--privacy", action="store_true", help="Mask emails and home paths")
    p_status.set_defaults(func=cmd_status)

    p_doc = sub.add_parser("doctor", help="Check installed open-source wheels (paseo, agy-lens, agent-desktop, apprise)")
    p_doc.set_defaults(func=cmd_doctor)

    p_sandbox = sub.add_parser("sandbox", help="Verify enforced sandbox prerequisites (image, Docker, containerized Paseo endpoint)")
    p_sandbox.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_sandbox.set_defaults(func=cmd_sandbox)

    p_gate = sub.add_parser("release-gate", help="Run the local v1.0 GA release gate")
    p_gate.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_gate.set_defaults(func=cmd_release_gate)

    p_wake = sub.add_parser("wakeup", help="Warm up Antigravity 5h rolling quota window")
    p_wake.set_defaults(func=cmd_wakeup)

    p_wt = sub.add_parser("create-worktree", help="Create isolated worktree for a project")
    p_wt.add_argument("--project", required=True)
    p_wt.add_argument("--slug", required=True)
    p_wt.add_argument("--base", default="HEAD")
    p_wt.add_argument("--task-id", default="")
    p_wt.set_defaults(func=cmd_create_worktree)

    p_reg = sub.add_parser("register-delivery", help="Register worktree build for Yellow-Zone approval")
    p_reg.add_argument("--task-id", required=True)
    p_reg.add_argument("--worktree", required=True)
    p_reg.add_argument("--branch", required=True)
    p_reg.add_argument("--head-sha", required=True)
    p_reg.add_argument("--diff-stat", default="")
    p_reg.add_argument("--diff-file", default="")
    p_reg.add_argument("--verify-output", default="")
    p_reg.add_argument("--verify-file", default="")
    p_reg.add_argument("--cost", default="0-Token / local check")
    p_reg.add_argument("--title", default="")
    p_reg.add_argument("--project", default="")
    p_reg.set_defaults(func=cmd_register_delivery)

    p_app = sub.add_parser("approve", help="Approve and merge a task")
    p_app.add_argument("task_id")
    p_app.set_defaults(func=cmd_approve)

    p_rev = sub.add_parser("revise", help="Request revision on a task")
    p_rev.add_argument("task_id")
    p_rev.add_argument("note")
    p_rev.set_defaults(func=cmd_revise)

    p_nt = sub.add_parser("notify-test", help="Send an Apprise / Telegram test message")
    p_nt.set_defaults(func=cmd_notify_test)

    p_rt = sub.add_parser("refresh-telemetry", help="Refresh live probes (Antigravity, Colab, Flow, Drive, Wheels)")
    p_rt.set_defaults(func=cmd_refresh_telemetry)

    p_d = sub.add_parser("daemon", help="Run watcher daemon and cockpit HTTP server")
    p_d.set_defaults(func=cmd_daemon)

    p_init = sub.add_parser("init", help="Initialize secrets.env, workspace directories, and registry")
    p_init.set_defaults(func=cmd_init)

    p_svc = sub.add_parser("service", help="Manage background service (launchd / systemd)")
    p_svc.add_argument("action", choices=["install", "status", "restart", "uninstall"])
    p_svc.set_defaults(func=cmd_service)

    p_gcp = sub.add_parser("sync-gcp-credits", help="Headlessly read active GCP Billing Credits table (incl. VPS/API deductions)")
    p_gcp.set_defaults(func=cmd_sync_gcp)

    p_gcpl = sub.add_parser("gcp-login", help="Open one-time browser login for Google Cloud Billing Credits probe")
    p_gcpl.set_defaults(func=cmd_gcp_login)

    p_res = sub.add_parser("research", help="Run deep research via gpt-researcher (local/other providers; not Google compute)")
    p_res.add_argument("query")
    p_res.add_argument("--backend", default="")
    p_res.add_argument("--source", default="web")
    p_res.add_argument("--out", default="")
    p_res.add_argument("--json", action="store_true")
    p_res.set_defaults(func=cmd_research)

    p_plan = sub.add_parser("plan", help="Advisory orchestration preview: goal -> DAG -> agent routing + cost (suggest only, never executes)")
    p_plan.add_argument("goal", nargs="?", default="")
    p_plan.add_argument("--project", default="")
    p_plan.add_argument("--budget", type=float, default=None, help="Total cash budget cap in USD")
    p_plan.add_argument("--per-task-budget", type=float, default=None, dest="per_task_budget", help="Per-node cash cap in USD")
    p_plan.add_argument("--max-nodes", type=int, default=6, dest="max_nodes")
    p_plan.add_argument("--graph", default="", help="Path to an edited DAG JSON (as returned in `dag`) to re-route")
    p_plan.add_argument("--override", action="append", default=[], help="Pin a node: node_id=provider/model (repeatable)")
    p_plan.add_argument("--offline", action="store_true", help="Skip live quota telemetry")
    p_plan.add_argument("--no-save", action="store_true", dest="no_save", help="Do not persist the plan for the cockpit")
    p_plan.add_argument("--json", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_value = sub.add_parser("value", help="Monthly verified output, cost, and ROI")
    p_value.add_argument("--month", metavar="YYYY-MM")
    p_value.add_argument("--json", action="store_true")
    p_value.set_defaults(func=cmd_value)

    p_schedule = sub.add_parser("schedule", help="Manage quota-aware schedules")
    schedule_actions = p_schedule.add_subparsers(dest="schedule_action", required=True)
    schedule_actions.add_parser("ls", help="List local schedules")
    p_add = schedule_actions.add_parser("add", help="Save a schedule; optionally register a Paseo trigger")
    p_add.add_argument("name")
    p_add.add_argument("goal")
    p_add.add_argument("--repo", default=".")
    p_add.add_argument("--timezone", default="UTC")
    p_add.add_argument("--window", default="00-06", help="Off-peak window (HH-HH)")
    p_add.add_argument("--cron")
    p_add.add_argument("--trigger", choices=("schedule", "heartbeat"))
    p_run = schedule_actions.add_parser("run", help="Preview by default; --run executes one tick")
    p_run.add_argument("name")
    p_run.add_argument("--run", action="store_true")
    p_run.add_argument("--offline", action="store_true")
    p_schedule.set_defaults(func=cmd_schedule)

    p_disp = sub.add_parser("dispatch", help="Dispatch the plan to Paseo (DRY-RUN by default; --run executes; never merges main)")
    p_disp.add_argument("goal", nargs="?", default="", help="Goal to plan+dispatch (default: reuse last saved plan)")
    p_disp.add_argument("--plan-file", default="", dest="plan_file", help="Path to a plan JSON (output of `pro plan --json`)")
    p_disp.add_argument("--project", default="")
    p_disp.add_argument("--repo", default="", help="Repo path for worktrees (default: registry lookup, else cwd)")
    p_disp.add_argument("--budget", type=float, default=None, help="Total cost cap in USD (RealCost)")
    p_disp.add_argument("--per-task-budget", type=float, default=None, dest="per_task_budget")
    p_disp.add_argument("--offline", action="store_true")
    p_disp.add_argument("--run", action="store_true", help="REAL run (also needs FLEET_ROUTER_ENABLED=1, AUTOPILOT assisted|auto, FLEET_EXECUTOR_DRY_RUN=0)")
    p_disp.add_argument("--wait", action="store_true", help="Block until the run finishes (poll + verify)")
    p_disp.add_argument("--wait-timeout", type=float, default=1800.0, dest="wait_timeout")
    p_disp.add_argument("--advance", default="", metavar="RUN_ID", help="Finalize finished agents / launch next wave")
    p_disp.add_argument("--status", action="store_true", help="Show kill switch, gates and recent runs")
    p_disp.add_argument("--kill", action="store_true", help="Kill switch: stop all running agents and block new dispatch")
    p_disp.add_argument("--hard", action="store_true", help="With --kill: delete agents instead of just stopping them")
    p_disp.add_argument("--release-kill", action="store_true", dest="release_kill")
    p_disp.add_argument("--json", action="store_true")
    p_disp.set_defaults(func=cmd_dispatch)

    p_maus = sub.add_parser("maus", help="Manage optional OpenMausBot service, team injection, and pairing")
    p_maus.add_argument("action", choices=["install", "status", "restart", "uninstall", "apply-team", "pair"])
    p_maus.set_defaults(func=cmd_maus)

    p_paseo = sub.add_parser("paseo-pair", help="Open Paseo Web UI / mint a phone pairing link")
    p_paseo.set_defaults(func=cmd_paseo_pair)

    p_reb = sub.add_parser("rebalance", help="Route idle OpenMausBot bots across quota pools using live telemetry")
    p_reb.add_argument("--dry-run", action="store_true", help="Preview model switches without applying")
    p_reb.add_argument("--include-other-engines", action="store_true", help="Also switch non-Antigravity bots")
    p_reb.add_argument("--json", action="store_true", help="Emit JSON output")
    p_reb.set_defaults(func=cmd_rebalance)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
