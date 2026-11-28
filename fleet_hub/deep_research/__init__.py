"""Deep Research adapter package.

Backend-agnostic. Default backend: gpt-researcher (open-source; runs on your own
LLM provider or a local model, never on the Google compute pool).

The concrete backend is imported lazily so the package installs/tests without the
heavy optional dependency present.
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path

from .base import ResearchRequest, ResearchResult
from .gpt_researcher_backend import get_backend


def _slug(text: str, n: int = 48) -> str:
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", text).strip("-").lower()
    return (s[:n].strip("-") or "research")


def run_research(
    db,
    query: str,
    secrets,
    out_dir: Path | None = None,
    report_source: str = "web",
    backend: str | None = None,
) -> ResearchResult:
    """Run a deep-research query through the configured backend and persist the report."""
    name = backend or getattr(secrets, "deep_research_backend", "gpt-researcher") or "gpt-researcher"
    be = get_backend(name, secrets)
    res = be.run(ResearchRequest(query=query, report_source=report_source))

    if res.ok and res.report_markdown.strip():
        d = out_dir or (Path(__file__).resolve().parent.parent.parent / "docs" / "research")
        d.mkdir(parents=True, exist_ok=True)
        fn = d / f"{datetime.date.today().isoformat()}-{_slug(query)}.md"
        header = (
            f"# Deep Research: {query}\n\n"
            f"> backend: {res.backend or name} · {datetime.datetime.now().isoformat(timespec='seconds')}\n\n"
        )
        body = header + res.report_markdown
        if res.citations:
            body += "\n\n## Sources\n" + "\n".join(f"- {u}" for u in res.citations)
        fn.write_text(body, encoding="utf-8")
        res.report_path = str(fn)

    try:
        db.add_research_report(query, res.backend or name, res.report_path, res.citations, res.ok)
        db.add_event("research", "RESEARCH_DONE" if res.ok else "RESEARCH_FAIL", f"{name}: {res.message[:200]}")
    except Exception:
        pass
    return res
