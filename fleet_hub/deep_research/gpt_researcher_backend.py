"""gpt-researcher backend (lazy import; requires optional `pip install gpt-researcher`).

Runs entirely on the configured LLM provider or a local model — it never uses the
Google Gemini compute pool. Configure via env (from secrets.env):
  FLEET_RESEARCH_LLM_PROVIDER=ollama|openai|anthropic|openrouter|...
  FLEET_RESEARCH_LLM_MODEL=<model>
  FLEET_RESEARCH_SEARCH_API=duckduckgo|searxng|tavily
  (plus the provider key + optional TAVILY_API_KEY)
"""
from __future__ import annotations

import asyncio
import os

from .base import ResearchRequest, ResearchResult


class GptResearcherBackend:
    name = "gpt-researcher"

    def __init__(self, secrets=None):
        self.secrets = secrets

    def _apply_env(self) -> None:
        s = self.secrets
        if not s:
            return
        provider = getattr(s, "research_llm_provider", "") or ""
        model = getattr(s, "research_llm_model", "") or ""
        search = getattr(s, "research_search_api", "") or ""
        if provider:
            os.environ["LLM_PROVIDER"] = provider
        if model:
            os.environ["SMART_LLM"] = model
            os.environ.setdefault("FAST_LLM", model)
        if search:
            os.environ["RETRIEVER"] = search

    def run(self, req: ResearchRequest) -> ResearchResult:
        try:
            from gpt_researcher import GPTResearcher  # lazy heavy import
        except Exception as exc:  # noqa: BLE001
            return ResearchResult(
                False,
                f"gpt-researcher 未安装：请先 `pip install gpt-researcher`（{exc}）",
                backend=self.name,
            )

        self._apply_env()

        async def _go():
            researcher = GPTResearcher(
                query=req.query,
                report_type="research_report",
                report_source=req.report_source,
            )
            await researcher.conduct_research()
            report = await researcher.write_report()
            try:
                sources = list(researcher.get_source_urls() or [])
            except Exception:  # noqa: BLE001
                sources = []
            return report or "", sources

        try:
            report, sources = asyncio.run(_go())
        except Exception as exc:  # noqa: BLE001
            return ResearchResult(False, f"gpt-researcher 执行失败：{exc}", backend=self.name)

        if not report.strip():
            return ResearchResult(False, "gpt-researcher 返回空报告", backend=self.name)
        return ResearchResult(True, "ok", report_markdown=report, citations=sources, backend=self.name)


def get_backend(name: str, secrets=None):
    n = (name or "").strip().lower()
    if n in ("", "gpt-researcher", "gpt_researcher", "gptr"):
        return GptResearcherBackend(secrets)
    raise ValueError(f"unknown deep research backend: {name!r} (supported: gpt-researcher)")
