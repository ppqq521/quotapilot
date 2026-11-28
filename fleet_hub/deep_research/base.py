"""Data structures shared by deep-research backends."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ResearchRequest:
    query: str
    report_source: str = "web"  # web | local | hybrid | azure | langchain_vectorstore ...


@dataclass
class ResearchResult:
    ok: bool
    message: str
    report_markdown: str = ""
    citations: list[str] = field(default_factory=list)
    backend: str = ""
    report_path: str = ""
