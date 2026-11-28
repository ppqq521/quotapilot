"""Localhost-only Web Cockpit HTTP server (approvals, live telemetry, calibration settings)."""

from __future__ import annotations

import base64
import hmac
import json
import os
import secrets
import stat
import tempfile
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .approval_md import render_approval_center
from .bridges import GITHUB_REPO_URL, check_github_starred, create_paseo_pair_link, run_wakeup_trigger, star_github_repo
from .cockpit_ui import render_cockpit_page
from .config import load_secrets, save_settings_patch
from .db import FleetDB
from .mausbot_bridge import apply_ultra_team, create_mausbot_pair_link, rebalance_openmausbot_models
from .notifier import send_test_message
from .planner import build_plan, load_last_plan, persist_plan
from .telemetry import collect_cockpit_snapshot, invalidate_telemetry_cache, sync_gcp_credits_live
from .worktree import approve_task, request_revision, resolve_repo_map

NUMERIC_SETTINGS = (
    "FLEET_SUBSCRIPTION_MONTHLY_USD",
    "PAID_API_MONTHLY_USD",
    "PAID_API_EXTERNAL_USED_USD",
    "FLOW_MONTHLY_CREDITS",
    "COLAB_MONTHLY_CU",
)
TEXT_SETTINGS = (
    "FLEET_CODING_MODEL",
    "FLEET_ROUTING_TRIAGE_MODEL",
    "GEMINI_TRIAGE_MODEL",
    "PASEO_URL",
    "OPENMAUSBOT_URL",
    "VPS_SSH_ALIAS",
    "FLEET_PROXY",
    "FLEET_NOTIFY_URLS",
)
SECRET_SETTINGS = (
    "GEMINI_PAID_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
)


def _cockpit_password(path: Path) -> str:
    # Publish a fully written, owner-only file atomically across daemon starts.
    if not path.exists():
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(secrets.token_hex(32))
                tmp.flush()
                try:
                    os.link(tmp.name, path)
                except FileExistsError:
                    pass
            finally:
                os.unlink(tmp.name)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r", encoding="ascii") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError(f"Cockpit password requires an owner-only regular file: {path}")
        password = stream.read(65)
    if len(password) != 64 or any(c not in "0123456789abcdef" for c in password):
        raise ValueError(f"Invalid cockpit password file: {path}")
    return password


class CockpitServer:
    """Thread-safe wrapper around ThreadingHTTPServer bound strictly to 127.0.0.1."""

    def __init__(self, db: FleetDB, ai_hub: Path, port: int = 7788) -> None:
        self.db = db
        self.ai_hub = ai_hub
        self.port = port
        self.csrf_token = self.db.get_or_create_csrf_token()
        password = _cockpit_password(db.db_path.with_name("cockpit.password"))
        self._authorization = b"Basic " + base64.b64encode(f"quotapilot:{password}".encode())
        self._serving = False
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._make_handler())
        self.port = self.server.server_port

    def serve_forever(self) -> None:
        self._serving = True
        try:
            self.server.serve_forever()
        finally:
            self._serving = False

    def shutdown(self) -> None:
        if self._serving:
            self.server.shutdown()
        self.server.server_close()

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        cockpit = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5.0

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, data: dict[str, Any]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, code: int, content: str) -> None:
                body = content.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _redirect(self, location: str, code: int = 303) -> None:
                self.send_response(code)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()


            def _authorized(self) -> bool:
                hosts = {f"localhost:{cockpit.port}", f"127.0.0.1:{cockpit.port}"}
                host_values = self.headers.get_all("Host", [])
                if len(host_values) != 1 or host_values[0] not in hosts:
                    self.send_error(403)
                    return False
                supplied = self.headers.get("Authorization", "").encode("latin-1")
                if not hmac.compare_digest(supplied, cockpit._authorization):
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="QuotaPilot"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return False
                return True

            def _is_same_origin(self) -> bool:
                origins = self.headers.get_all("Origin", [])
                return not origins or origins == ["http://" + self.headers["Host"]]

            def _read_body(self) -> str | None:
                if "Transfer-Encoding" in self.headers:
                    self.send_error(400, "Transfer encoding unsupported")
                    return None
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    self.send_error(400, "Invalid Content-Length")
                    return None
                digits = lengths[0].lstrip("0") or "0"
                if len(digits) > 5 or int(digits) > 65536:
                    self.send_error(413)
                    return None
                length = int(digits)
                data = bytearray()
                deadline = time.monotonic() + self.timeout
                while len(data) < length:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.send_error(408)
                        return None
                    self.connection.settimeout(remaining)
                    try:
                        chunk = self.rfile.read1(length - len(data))
                    except TimeoutError:
                        self.connection.settimeout(self.timeout)
                        self.send_error(408)
                        return None
                    if not chunk:
                        self.send_error(400, "Incomplete body")
                        return None
                    data.extend(chunk)
                self.connection.settimeout(self.timeout)
                return data.decode("utf-8", errors="replace")

            def do_GET(self) -> None:
                if not self._authorized():
                    return
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                privacy_q = qs.get("privacy", [""])[0]
                privacy = True if privacy_q == "1" else (False if privacy_q == "0" else None)
                lang_q = qs.get("lang", [""])[0].lower()
                lang = lang_q if lang_q in ("zh", "en") else None

                if parsed.path in (
                    "/api/approve",
                    "/api/revise",
                    "/api/refresh-telemetry",
                    "/api/settings",
                    "/api/notify-test",
                    "/api/sync-gcp-credits",
                    "/api/sync-maus-team",
                    "/api/maus-pair",
                    "/api/wakeup",
                    "/api/rebalance",
                    "/api/github-star-dismiss",
                    "/api/route/apply",
                    "/api/route/advance",
                    "/api/route/kill",
                ):
                    self._redirect("/", code=302)
                    return

                if parsed.path == "/metrics":
                    from .metrics import render_metrics

                    body = render_metrics(cockpit.db, load_secrets()).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parsed.path == "/api/route/status":
                    from .executor import executor_status

                    self._send_json(200, {"ok": True, **executor_status(cockpit.db, load_secrets())})
                    return

                if parsed.path == "/api/health":
                    runtime = load_secrets()
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "port": cockpit.port,
                            "paid_api_enabled": runtime.paid_api_enabled,
                            "telegram_enabled": runtime.telegram_enabled,
                            "notify_enabled": runtime.notify_enabled,
                            "awaiting_count": len(cockpit.db.list_tasks(status="AWAITING_APPROVAL")),
                        },
                    )
                    return

                if parsed.path == "/api/state":
                    snap = collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, privacy=privacy)
                    self._send_json(
                        200,
                        {
                            "tasks": cockpit.db.list_tasks(limit=50),
                            "pools": snap["pools"],
                            "advisor": snap["advisor"],
                            "routing": snap.get("routing"),
                            "bridges": snap["bridges"],
                            "lens": snap["lens"],
                            "capabilities": snap.get("capabilities"),
                            "repos": list(resolve_repo_map(cockpit.ai_hub).values()),
                            "events": cockpit.db.recent_events(20),
                        },
                    )
                    return

                if parsed.path == "/api/github-star":
                    info = check_github_starred(load_secrets())
                    maturity = cockpit.db.get_usage_maturity()
                    if info.get("starred") is None and maturity["starred_recorded"]:
                        info["starred"] = True
                    info["maturity"] = maturity
                    self._send_json(200, info)
                    return

                if parsed.path == "/api/plan":
                    plan = load_last_plan(cockpit.db)
                    if plan is None:
                        self._send_json(404, {"ok": False, "error": "no_plan", "plan": None})
                    else:
                        self._send_json(200, {"ok": True, "plan": plan, **plan})
                    return

                if parsed.path == "/":
                    msg = qs.get("msg", [""])[0]
                    ok_flag = qs.get("ok", [""])[0]
                    self._send_html(200, cockpit.render_html(msg=msg, ok_flag=ok_flag, privacy=privacy, lang=lang))
                    return

                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                if not self._authorized():
                    return
                ctype = self.headers.get("Content-Type", "")
                is_json = "application/json" in ctype

                if not self._is_same_origin():
                    if is_json:
                        self._send_json(403, {"ok": False, "error": "forbidden_origin"})
                    else:
                        self._redirect("/?ok=0&msg=" + urllib.parse.quote("非法请求来源"))
                    return

                raw_body = self._read_body()
                if raw_body is None:
                    return
                if is_json:
                    try:
                        form = json.loads(raw_body)
                        if not isinstance(form, dict):
                            self.send_error(400, "Expected JSON object")
                            return
                    except json.JSONDecodeError:
                        self._send_json(400, {"ok": False, "error": "invalid_json"})
                        return
                else:
                    parsed_qs = urllib.parse.parse_qs(raw_body, keep_blank_values=True)
                    form = {k: v[0] for k, v in parsed_qs.items()}

                def _home_redirect_url(ok_val: str, msg_val: str) -> str:
                    params: list[tuple[str, str]] = [("ok", ok_val), ("msg", msg_val)]
                    lang_val = str(form.get("lang") or "").strip().lower()
                    priv_val = str(form.get("privacy") or "").strip()
                    if not lang_val or not priv_val:
                        ref = self.headers.get("Referer", "")
                        if ref:
                            ref_qs = urllib.parse.parse_qs(urllib.parse.urlparse(ref).query)
                            if not lang_val and ref_qs.get("lang", [""])[0].lower() in ("zh", "en"):
                                lang_val = ref_qs["lang"][0].lower()
                            if not priv_val and ref_qs.get("privacy", [""])[0] in ("0", "1"):
                                priv_val = ref_qs["privacy"][0]
                    if lang_val in ("zh", "en"):
                        params.append(("lang", lang_val))
                    if priv_val in ("0", "1"):
                        params.append(("privacy", priv_val))
                    return "/?" + urllib.parse.urlencode(params)

                expected_csrf = cockpit.db.get_or_create_csrf_token()
                if form.get("csrf") != expected_csrf:
                    if is_json:
                        self._send_json(403, {"ok": False, "error": "invalid_csrf"})
                    else:
                        self._redirect(_home_redirect_url("0", "页面会话已刷新，请重试"))
                    return

                parsed = urllib.parse.urlparse(self.path)
                if parsed.path in (
                    "/api/refresh-telemetry",
                    "/api/wakeup",
                    "/api/sync-gcp-credits",
                    "/api/settings",
                    "/api/approve",
                    "/api/revise",
                    "/api/paseo-pair",
                    "/api/maus-pair",
                    "/api/sync-maus-team",
                    "/api/rebalance",
                    "/api/research",
                    "/api/plan",
                    "/api/route/apply",
                    "/api/route/advance",
                    "/api/route/kill",
                ):
                    cockpit.db.increment_meta_int("cockpit_user_ops")

                if parsed.path == "/api/refresh-telemetry":
                    invalidate_telemetry_cache()
                    collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    if is_json:
                        self._send_json(200, {"ok": True, "message": "实时探针已刷新"})
                    else:
                        self._redirect(_home_redirect_url("1", "实时探针已刷新（已同步全部算力池与开源轮子状态）"))
                    return

                if parsed.path == "/api/notify-test":
                    ok, msg = send_test_message(load_secrets())
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/sync-gcp-credits":
                    ok, msg, parsed_gcp = sync_gcp_credits_live(cockpit.db)
                    if ok:
                        collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "data": parsed_gcp})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/sync-maus-team":
                    ok, msg = apply_ultra_team(load_secrets())
                    invalidate_telemetry_cache()
                    collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/maus-pair":
                    ok, msg, pair_url = create_mausbot_pair_link(load_secrets())
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "pair_url": pair_url})
                    elif ok and pair_url:
                        self._redirect(pair_url, code=303)
                    else:
                        self._redirect(_home_redirect_url("0", msg))
                    return

                if parsed.path == "/api/paseo-pair":
                    ok, msg, pair_url = create_paseo_pair_link(load_secrets())
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "pair_url": pair_url})
                    elif ok and pair_url:
                        self._redirect(pair_url, code=303)
                    else:
                        self._redirect(_home_redirect_url("0", msg))
                    return

                if parsed.path == "/api/wakeup":
                    ok, msg = run_wakeup_trigger()
                    invalidate_telemetry_cache()
                    collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/rebalance":
                    snap = collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    ok, msg, changes = rebalance_openmausbot_models(load_secrets(), snap.get("routing") or {})
                    invalidate_telemetry_cache()
                    collect_cockpit_snapshot(cockpit.db, cockpit.ai_hub, force=True)
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "changes": changes})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/settings":
                    ok, msg = cockpit.apply_settings_form(form)
                    if is_json:
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                    else:
                        self._redirect(_home_redirect_url("1" if ok else "0", msg))
                    return

                if parsed.path == "/api/github-star":
                    ok, msg, star_data = star_github_repo(load_secrets())
                    if ok:
                        cockpit.db.set_meta("github_repo_starred", "1")
                        cockpit.db.set_meta("github_star_dismissed", "1")
                        cockpit.db.add_event("cockpit", "GITHUB_STARRED", msg)
                    if is_json:
                        self._send_json(200, {"ok": ok, "message": msg, **star_data})
                    elif ok:
                        self._redirect(_home_redirect_url("1", msg))
                    else:
                        self._redirect(str(star_data.get("fallback_url") or GITHUB_REPO_URL), code=303)
                    return

                if parsed.path == "/api/github-star-dismiss":
                    cockpit.db.set_meta("github_star_dismissed", "1")
                    if is_json:
                        self._send_json(200, {"ok": True})
                    else:
                        self._redirect("/")
                    return

                if parsed.path == "/api/plan":
                    goal = str(form.get("goal") or "").strip()
                    graph_raw = form.get("graph")
                    overrides_raw = form.get("overrides")

                    def _json_field(value: Any, field: str) -> dict[str, Any] | None:
                        if value in (None, "", {}):
                            return None
                        if isinstance(value, dict):
                            return value
                        try:
                            parsed_val = json.loads(str(value))
                        except json.JSONDecodeError:
                            raise ValueError(f"{field} must be valid JSON") from None
                        if not isinstance(parsed_val, dict):
                            raise ValueError(f"{field} must be a JSON object")
                        return parsed_val

                    if not goal and not graph_raw:
                        self._send_json(400, {"ok": False, "error": "empty_goal"})
                        return
                    if len(goal) > 4000:
                        self._send_json(400, {"ok": False, "error": "goal_too_long"})
                        return
                    try:
                        graph_override = _json_field(graph_raw, "graph")
                        model_overrides = _json_field(overrides_raw, "overrides")
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": "invalid_json", "message": str(exc)})
                        return

                    def _opt_float(key: str) -> float | None:
                        raw_val = str(form.get(key) or "").strip()
                        if not raw_val:
                            return None
                        val = float(raw_val)
                        if val < 0:
                            raise ValueError(f"{key} must be >= 0")
                        return val

                    try:
                        budget = _opt_float("budget")
                        per_task = _opt_float("per_task_budget")
                        max_nodes = int(str(form.get("max_nodes") or "6").strip() or "6")
                    except (TypeError, ValueError) as exc:
                        self._send_json(400, {"ok": False, "error": "invalid_budget", "message": str(exc)})
                        return
                    max_nodes = max(1, min(20, max_nodes))

                    runtime = load_secrets()
                    try:
                        res = build_plan(
                            goal=goal,
                            project=str(form.get("project") or "").strip(),
                            db=cockpit.db,
                            ai_hub=cockpit.ai_hub,
                            secrets=runtime,
                            max_nodes=max_nodes,
                            graph_override=graph_override,
                            model_overrides=model_overrides,
                            cost_cap_usd=budget,
                            per_task_cap_usd=per_task,
                        )
                    except Exception as exc:  # never leak a stack trace to the UI
                        self._send_json(400, {"ok": False, "error": "plan_failed", "message": str(exc)[:400]})
                        return

                    payload = res.to_dict()
                    if res.ok:
                        try:
                            persist_plan(cockpit.db, res, secrets=runtime)
                        except Exception:
                            pass
                    cockpit.db.add_event(
                        "plan",
                        "PLAN_READY" if res.ok else "PLAN_FAIL",
                        f"{res.goal[:120]} | nodes={len(res.assignments)} | cost=${res.est_cost:.4f}",
                    )
                    if is_json:
                        self._send_json(200 if res.ok else 400, payload)
                    else:
                        self._redirect(_home_redirect_url("1" if res.ok else "0", res.message))
                    return

                if parsed.path == "/api/route/apply":
                    from . import executor as ex

                    def _truthy(v: Any) -> bool:
                        return str(v).strip().lower() in ("1", "true", "yes", "on")

                    # Dry-run unless the caller *explicitly* asks for a real run.
                    real = ("dry_run" in form and not _truthy(form.get("dry_run"))) or _truthy(form.get("run"))
                    runtime = load_secrets()
                    if real and str(form.get("confirm") or "") != "RUN":
                        self._send_json(400, {"ok": False, "error": "confirm_required",
                                              "message": "真跑需要显式确认（confirm=RUN）", "executed": False})
                        return
                    try:
                        budget = float(form["budget"]) if str(form.get("budget") or "").strip() else None
                        per_task = float(form["per_task_budget"]) if str(form.get("per_task_budget") or "").strip() else None
                        if (budget is not None and budget < 0) or (per_task is not None and per_task < 0):
                            raise ValueError("budget must be >= 0")
                    except (TypeError, ValueError) as exc:
                        self._send_json(400, {"ok": False, "error": "invalid_budget", "message": str(exc)})
                        return
                    goal = str(form.get("goal") or "").strip()
                    try:
                        if goal:  # never accept client-supplied assignments: re-plan or reuse the server's last plan
                            plan_dict = build_plan(
                                goal=goal, project=str(form.get("project") or "").strip(), db=cockpit.db,
                                ai_hub=cockpit.ai_hub, secrets=runtime, cost_cap_usd=budget, per_task_cap_usd=per_task,
                            ).to_dict()
                        else:
                            plan_dict = load_last_plan(cockpit.db)
                        if not plan_dict:
                            self._send_json(404, {"ok": False, "error": "no_plan", "message": "请先生成编排预览", "executed": False})
                            return
                        res = ex.dispatch(plan_dict, db=cockpit.db, ai_hub=cockpit.ai_hub, secrets=runtime,
                                          dry_run=not real, cost_cap_usd=budget, per_task_cap_usd=per_task)
                    except Exception as exc:
                        self._send_json(400, {"ok": False, "error": "dispatch_failed", "message": str(exc)[:400], "executed": False})
                        return
                    cockpit.db.add_event("executor", "DISPATCH_RUN" if real else "DISPATCH_DRYRUN",
                                         f"{res.get('goal', '')[:100]} | ok={res.get('ok')} | calls={len(res.get('calls') or [])}")
                    self._send_json(200 if res.get("ok") else 400, res)
                    return

                if parsed.path == "/api/route/advance":
                    from . import executor as ex

                    try:
                        run = ex.advance_run(cockpit.db, str(form.get("run_id") or ""), secrets=load_secrets(), ai_hub=cockpit.ai_hub)
                    except KeyError:
                        self._send_json(404, {"ok": False, "error": "unknown_run"})
                        return
                    except Exception as exc:
                        self._send_json(400, {"ok": False, "error": "advance_failed", "message": str(exc)[:400]})
                        return
                    render_approval_center(cockpit.db, cockpit.ai_hub, load_secrets())
                    self._send_json(200, {"ok": True, "message": f"{run['run_id']}: {run['status']}", "run": ex.run_summary(run)})
                    return

                if parsed.path == "/api/route/kill":
                    from . import executor as ex

                    if str(form.get("release") or "").strip().lower() in ("1", "true", "yes", "on"):
                        self._send_json(200, ex.release_kill(cockpit.db))
                    else:
                        res = ex.engage_kill(cockpit.db, secrets=load_secrets(), hard=str(form.get("hard") or "") in ("1", "true"))
                        self._send_json(200 if res["ok"] else 500, res)
                    return

                if parsed.path == "/api/research":
                    from .deep_research import run_research

                    query = str(form.get("query") or "").strip()
                    if not query:
                        self._send_json(400, {"ok": False, "error": "empty_query"})
                        return
                    res = run_research(
                        cockpit.db,
                        query,
                        load_secrets(),
                        report_source=str(form.get("source") or "web"),
                        backend=(str(form.get("backend") or "") or None),
                    )
                    if is_json:
                        self._send_json(
                            200 if res.ok else 400,
                            {
                                "ok": res.ok,
                                "message": res.message,
                                "backend": res.backend,
                                "report_path": res.report_path,
                                "citations": res.citations,
                            },
                        )
                    else:
                        self._redirect(_home_redirect_url("1" if res.ok else "0", res.message))
                    return

                task_id = str(form.get("task_id", "")).strip()
                if parsed.path == "/api/approve":
                    ok, msg = approve_task(cockpit.db, cockpit.ai_hub, task_id, actor="cockpit")
                elif parsed.path == "/api/revise":
                    ok, msg = request_revision(cockpit.db, task_id, str(form.get("note", "")))
                else:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return

                render_approval_center(cockpit.db, cockpit.ai_hub, load_secrets())
                if is_json:
                    self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                else:
                    self._redirect(_home_redirect_url("1" if ok else "0", msg))

        return Handler

    def apply_settings_form(self, form: dict[str, Any]) -> tuple[bool, str]:
        """Validate and persist calibration/config edits safely into secrets.env."""
        patch: dict[str, str] = {}
        for key in NUMERIC_SETTINGS:
            if key not in form:
                continue
            raw_val = str(form.get(key) or "").strip()
            if not raw_val:
                patch[key] = ""
                continue
            try:
                num = float(raw_val)
                if num < 0:
                    return False, f"{key} 不能为负数"
                patch[key] = f"{num:g}"
            except ValueError:
                return False, f"{key} 必须是合法数字"

        for key in TEXT_SETTINGS:
            if key in form:
                patch[key] = str(form.get(key) or "").strip()

        for key in SECRET_SETTINGS:
            raw_secret = str(form.get(key) or "").strip()
            if raw_secret:
                patch[key] = raw_secret

        save_settings_patch(patch)
        updated = load_secrets()
        self.db.sync_pool_budget("paid_gemini_api", updated.paid_api_monthly_usd)
        self.db.sync_pool_budget("colab_cu", updated.colab_monthly_cu)
        self.db.sync_pool_budget("flow_credits", updated.flow_monthly_credits)
        invalidate_telemetry_cache()
        collect_cockpit_snapshot(self.db, self.ai_hub, force=True)
        return True, f"配置已保存并热生效（{updated.plan_label} 月费: ${updated.subscription_monthly_usd:g}，本月 API 赠金总额: ${updated.paid_api_monthly_usd:g}，外部已用校准: ${updated.paid_api_external_used_usd:g}）"

    def render_html(
        self,
        msg: str = "",
        ok_flag: str = "",
        privacy: bool | None = None,
        lang: str | None = None,
    ) -> str:
        runtime = load_secrets()
        use_privacy = runtime.fleet_privacy_mode if privacy is None else privacy
        use_lang = runtime.ui_lang if lang is None else lang
        csrf_token = self.db.get_or_create_csrf_token()
        awaiting = self.db.list_tasks(status="AWAITING_APPROVAL", limit=20)
        others = [t for t in self.db.list_tasks(limit=30) if t["status"] != "AWAITING_APPROVAL"]
        snap = collect_cockpit_snapshot(self.db, self.ai_hub, privacy=use_privacy)
        repos = list(resolve_repo_map(self.ai_hub).values())
        plan = load_last_plan(self.db)
        from .executor import executor_status

        try:
            executor = executor_status(self.db, runtime)
        except Exception:
            executor = None
        return render_cockpit_page(
            runtime=runtime,
            csrf_token=csrf_token,
            awaiting=awaiting,
            others=others,
            pools=snap["pools"],
            advisor=snap["advisor"],
            routing=snap.get("routing"),
            lens=snap.get("lens"),
            bridges=snap["bridges"],
            capabilities=snap.get("capabilities"),
            repos=repos,
            plan=plan,
            executor=executor,
            msg=msg,
            ok_flag=ok_flag,
            privacy=use_privacy,
            lang=use_lang,
        )
