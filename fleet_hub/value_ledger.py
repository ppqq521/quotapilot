"""Per-attempt accounting and monthly ROI for verified work."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from .db import current_month


def amount(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def record_attempt(
    db, run, node, *, finished_at=None, passed=None, actual_cost=None
):
    tier = node["tiers"][node["tier"]]
    assignment = node["assignment"]
    attempt = len(node["attempts"]) + 1
    with db._connect() as conn:
        conn.execute(
            """INSERT INTO value_ledger
                (run_id, node_id, attempt, started_at, finished_at, passed, estimated_cost_usd,
                 actual_cost_usd, value_usd)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(run_id, node_id, attempt) DO UPDATE SET
                   finished_at=excluded.finished_at, passed=excluded.passed,
                   actual_cost_usd=excluded.actual_cost_usd, value_usd=excluded.value_usd
               WHERE excluded.finished_at IS NOT NULL AND value_ledger.finished_at IS NULL""",
            (run["run_id"], assignment["node_id"], attempt, node["launched_at"], finished_at,
             passed, amount(tier.get("real_cost_usd")), amount(actual_cost),
             amount(assignment.get("value_usd")) if passed else None),
        )

        if passed is not None:
            elapsed = (datetime.fromisoformat(finished_at) -
                       datetime.fromisoformat(node["launched_at"])).total_seconds()
            conn.execute(
                """INSERT OR IGNORE INTO routing_feedback
                    (run_id, node_id, attempt, task_type, model, harness, passed,
                     estimated_cost_usd, actual_cost_usd, elapsed_seconds)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run["run_id"], assignment["node_id"], attempt, assignment["type"], tier["model"],
                 tier.get("harness") or tier["provider"], passed,
                 amount(tier.get("real_cost_usd")), amount(actual_cost), max(0, elapsed)),
            )


def routing_adjustments(db):
    """Shrink observed reward toward the existing prior with four neutral samples."""
    with db._connect() as conn:
        rows = conn.execute("""
            SELECT task_type, model, harness,
                SUM(CASE WHEN passed = 0 THEN -0.25 WHEN attempt = 1 THEN 0.25 ELSE 0.05 END
                    - CASE WHEN actual_cost_usd > estimated_cost_usd
                           THEN 0.10 * (1 - estimated_cost_usd / actual_cost_usd) ELSE 0 END)
                / (4 + COUNT(*)) AS adjustment
            FROM routing_feedback GROUP BY task_type, model, harness
        """).fetchall()
    return {(row["task_type"], row["model"], row["harness"]): row["adjustment"] for row in rows}


def monthly_report(db, month=None):
    month = month or current_month()
    try:
        start = date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise ValueError("月份格式应为 YYYY-MM") from exc
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM value_ledger WHERE started_at LIKE ?", (start.isoformat()[:7] + "-%",)
        ).fetchall()
    delivered = [row for row in rows if row["passed"]]
    actual = [row["actual_cost_usd"] for row in rows if row["actual_cost_usd"] is not None]
    valued = [row["value_usd"] for row in delivered if row["value_usd"] is not None]
    cost = sum(actual)
    value = sum(valued)
    roi = (value - cost) / cost if len(actual) == len(rows) and len(valued) == len(delivered) and cost else None
    return {
        "month": month,
        "attempts": len(rows),
        "verified_outputs": len(delivered),
        "valued_outputs": len(valued),
        "measured_attempts": len(actual),
        "estimated_cost_usd": sum(row["estimated_cost_usd"] or 0 for row in rows),
        "actual_cost_usd": cost,
        "value_usd": value,
        "roi": roi,
    }


def render_markdown(report):
    roi = "缺少完整实耗或产出估值，或实耗为零" if report["roi"] is None else f'{report["roi"]:.1%}'
    return "\n".join([
        f'# QuotaPilot 月度 ROI · {report["month"]}', "",
        f'- 执行尝试 {report["attempts"]} 次',
        f'- 验证通过 {report["verified_outputs"]} 项，其中已估值 {report["valued_outputs"]} 项',
        f'- 预计 RealCost ${report["estimated_cost_usd"]:.4f}',
        f'- 已知实耗 ${report["actual_cost_usd"]:.4f}（{report["measured_attempts"]} 次）',
        f'- 已登记产出价值 ${report["value_usd"]:.4f}',
        f'- ROI · {roi}',
    ])
