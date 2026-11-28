"""Prometheus exposition backed by local SQLite aggregates."""

import json

from .db import FleetDB
from .executor import BUDGET_PREFIX, RUN_PREFIX, kill_engaged
from .config import RuntimeSecrets


def render_metrics(db: FleetDB, secrets: RuntimeSecrets) -> str:
    with db._connect() as conn:
        counts = conn.execute("""
            SELECT
                (SELECT COUNT(*) FROM tasks) AS tasks,
                (SELECT COUNT(*) FROM meta WHERE key GLOB ?) AS runs,
                (SELECT COUNT(*) FROM tasks
                    WHERE source_file = 'executor' AND status = 'RUNNING') AS agents
        """, (RUN_PREFIX + "*",)).fetchone()
        attempts = conn.execute("""
            SELECT COUNT(*) AS attempts, COUNT(actual_cost_usd) AS measured,
                   COUNT(CASE WHEN passed = 1 THEN value_usd END) AS valued,
                   COUNT(CASE WHEN passed = 1 THEN 1 END) AS passed,
                   COUNT(CASE WHEN passed = 0 THEN 1 END) AS failed
            FROM value_ledger
        """).fetchone()

    running_runs = 0
    unconfirmed_stops = 0
    for key in db.meta_keys(RUN_PREFIX):
        try:
            run = json.loads(db.get_meta(key) or "{}")
        except json.JSONDecodeError:
            continue
        if run.get("status") == "running":
            running_runs += 1
        elif run.get("status") == "killed_pending_stop":
            unconfirmed_stops += 1

    active_reservations = 0
    reserved_usd = 0.0
    actual_usd = 0.0
    for key in db.meta_keys(BUDGET_PREFIX):
        try:
            data = json.loads(db.get_meta(key) or "{}")
        except json.JSONDecodeError:
            continue
        if not data.get("closed"):
            active_reservations += 1
            reserved_usd += float(data.get("reserved") or 0.0)
        actual_usd += float(data.get("actual") or 0.0)

    samples = (
        ("tasks", "Stored tasks.", counts["tasks"]),
        ("runs", "Stored executor runs.", counts["runs"]),
        ("running_runs", "Executor runs currently in running state.", running_runs),
        ("unconfirmed_stops", "Runs left in killed_pending_stop.", unconfirmed_stops),
        ("agents_running", "Executor tasks marked running.", counts["agents"]),
        ("kill_switch", "Effective executor kill switch (1 if engaged).", int(kill_engaged(db, secrets))),
        ("active_run_claims", "Active cross-process run claims.", len(db.meta_keys("exec_claim:"))),
        ("budget_active_reservations", "Open budget reservations.", active_reservations),
        ("budget_reserved_usd", "Reserved RealCost across open runs.", round(reserved_usd, 6)),
        ("budget_actual_usd", "Recorded actual spend across runs.", round(actual_usd, 6)),
        ("roi_attempts", "Attempts in the value ledger.", attempts["attempts"]),
        ("roi_measured_attempts", "Attempts with measured cost.", attempts["measured"]),
        ("roi_valued_outputs", "Verified outputs with recorded value.", attempts["valued"]),
        ("verification_passed", "Attempts with a passing verification outcome.", attempts["passed"]),
        ("verification_failed", "Attempts with a failing verification outcome.", attempts["failed"]),
    )
    lines = []
    for key, description, value in samples:
        name = "quotapilot_" + key
        lines.extend((f"# HELP {name} {description}", f"# TYPE {name} gauge", f"{name} {value}"))
    return "\n".join(lines) + "\n"
