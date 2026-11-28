"""Prometheus exposition backed by local SQLite aggregates."""

from .db import FleetDB
from .executor import RUN_PREFIX, kill_engaged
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
    samples = (
        ("tasks", "Stored tasks.", counts["tasks"]),
        ("runs", "Stored executor runs.", counts["runs"]),
        ("agents_running", "Executor tasks marked running.", counts["agents"]),
        ("kill_switch", "Effective executor kill switch (1 if engaged).", int(kill_engaged(db, secrets))),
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
