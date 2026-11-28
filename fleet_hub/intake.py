"""Phase A intake: turn a free-form goal (or an AI-Projects INBOX) into structured requirements.

The intake layer is deliberately deterministic and zero-dependency: Phase A only
*suggests* an orchestration plan, so the same goal must always classify the same
way.  No model call happens here.

Safety notes:
- Research goals are tagged with the project-wide hard constraint that research
  must run on the user's own provider / local model, never on Google
  Gemini/Antigravity/Flow compute.
- High-risk goals (production/destructive/security/merge-to-main) are tagged so
  the router can apply a hard gate and require human approval.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Task kind keywords.  Longer/more specific phrases are weighted by occurrence.
_KIND_KEYWORDS: dict[str, tuple[str, ...]] = {
    "research": (
        "调研",
        "研究",
        "research",
        "survey",
        "compare",
        "对比",
        "评估",
        "investigate",
        "白皮书",
        "literature",
    ),
    "security": (
        "安全",
        "security",
        "auth",
        "oauth",
        "认证",
        "鉴权",
        "权限",
        "加密",
        "漏洞",
        "vulnerab",
        "xss",
        "csrf",
        "injection",
        "密钥",
        "secret",
        "credential",
    ),
    "docs": (
        "文档",
        "docs",
        "readme",
        "教程",
        "guide",
        "说明",
        "注释",
        "changelog",
    ),
    "test": (
        "测试",
        "test",
        "单测",
        "unittest",
        "pytest",
        "覆盖率",
        "coverage",
        "e2e",
    ),
    "refactor": (
        "重构",
        "refactor",
        "cleanup",
        "清理",
        "拆分",
        "解耦",
        "重写",
        "rewrite",
    ),
    "bugfix": (
        "修复",
        "bug",
        "fix",
        "故障",
        "报错",
        "错误",
        "regression",
        "回归",
    ),
    "infra": (
        "部署",
        "deploy",
        "docker",
        "ci/cd",
        "kubernetes",
        "k8s",
        "infra",
        "运维",
        "监控",
        "terraform",
        "容器",
    ),
    "data": (
        "数据",
        "data",
        "etl",
        "sql",
        "数据库",
        "迁移",
        "migration",
        "报表",
        "dashboard",
    ),
    "ui": (
        "界面",
        "ui",
        "ux",
        "前端",
        "frontend",
        "页面",
        "样式",
        "css",
        "react",
        "vue",
    ),
    "feature": (
        "实现",
        "新增",
        "添加",
        "feature",
        "build",
        "开发",
        "支持",
        "集成",
        "integrate",
    ),
}

# task_kind values understood by taskgraph.decompose().
_TEMPLATE_KIND: dict[str, str] = {
    "research": "research",
    "docs": "docs",
    "test": "test",
    "refactor": "refactor",
    "bugfix": "bugfix",
    "infra": "infra",
    "data": "data",
    "security": "feature",
    "ui": "feature",
    "feature": "feature",
}

_HIGH_RISK_PHRASES: tuple[str, ...] = (
    "删除生产",
    "删除数据",
    "drop table",
    "rm -rf",
    "force push",
    "合并 main",
    "merge main",
    "生产环境",
    "prod deploy",
    "production deploy",
    "密钥泄露",
    "credential leak",
    "支付",
    "payment",
    "billing",
    "迁移",
    "migration",
    "schema change",
)

_MEDIUM_RISK_PHRASES: tuple[str, ...] = (
    "重构",
    "refactor",
    "部署",
    "deploy",
    "数据库",
    "database",
    "并发",
    "concurrency",
    "权限",
    "docker",
    "infra",
    "依赖升级",
    "upgrade dependency",
)

_RESEARCH_SAFETY_REQUIREMENT = (
    "调研只允许使用自有 provider / 本地模型，禁止调用 Google Gemini/Antigravity/Flow 算力池"
)
_HUMAN_MERGE_REQUIREMENT = "合并 main 前必须由人类审批（Phase A 只出计划，不执行）"
_NO_SECRET_REQUIREMENT = "可改文件白名单之外的路径一律不碰；禁止读取或写入 secrets/密钥"
_TESTS_GREEN_REQUIREMENT = "改动后保持现有测试全绿（.venv/bin/python -m unittest discover -s tests -v）"


@dataclass
class IntakeResult:
    """Structured requirements extracted from a goal."""

    goal: str
    project: str = ""
    task_kind: str = "feature"
    task_types: list[str] = field(default_factory=list)
    requirements: list[str] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)
    risk: str = "low"
    security_sensitive: bool = False
    research_sensitive: bool = False
    needs_docs: bool = False
    context_tokens: int = 12_000
    keywords: list[str] = field(default_factory=list)
    source: str = "goal"

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "project": self.project,
            "task_kind": self.task_kind,
            "task_types": list(self.task_types),
            "requirements": list(self.requirements),
            "constraints": dict(self.constraints),
            "risk": self.risk,
            "security_sensitive": self.security_sensitive,
            "research_sensitive": self.research_sensitive,
            "needs_docs": self.needs_docs,
            "context_tokens": self.context_tokens,
            "keywords": list(self.keywords),
            "source": self.source,
        }


def _norm(text: str) -> str:
    return (text or "").lower()


def _count_word(low: str, word: str) -> int:
    """Count occurrences of ``word`` in already-lowercased ``low``.

    Short ASCII keywords (``ui``, ``ux``, ``etl``, ``sql``, ``bug`` ...) must not match inside
    unrelated words (``build``, ``guide``, ``settle``), so they need a word boundary
    (3 chars or fewer: both sides; longer: a leading boundary so ``tests``/``testing`` still hit).
    CJK and punctuation-bearing keywords use plain substring counting.
    """
    if not word.isascii() or not word.replace("-", "").isalnum():
        return low.count(word)
    if len(word) <= 3:
        pattern = rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])"
    else:
        pattern = rf"(?<![a-z0-9]){re.escape(word)}"
    return len(re.findall(pattern, low))


def _keyword_hits(text: str) -> dict[str, int]:
    low = _norm(text)
    return {kind: sum(_count_word(low, word) for word in words) for kind, words in _KIND_KEYWORDS.items()}


def _pick_kind(hits: dict[str, int]) -> str:
    # Deterministic tie-break: research/security/docs/test/... first by declared order.
    order = ("research", "security", "docs", "test", "refactor", "bugfix", "infra", "data", "ui", "feature")
    # Docs/tests are usually a *by-product* of a feature goal ("实现 X 并补充文档"), so they need a
    # clearly stronger signal than the main kind to win a tie.
    weight = {"docs": 0.5, "test": 0.75}
    best = "feature"
    best_score = 0.0
    for kind in order:
        score = hits.get(kind, 0) * weight.get(kind, 1.0)
        if score > best_score:
            best = kind
            best_score = score
    return best


def estimate_context_tokens(goal: str) -> int:
    """Rough projected context footprint, used to price 200K/272K context cliffs.

    This is intentionally conservative and explainable.  It is only an estimate
    for planning; the executor (Phase B) will replace it with the real prompt
    token count.
    """
    text = _norm(goal)
    base = 12_000
    if any(k in text for k in ("全仓库", "整个仓库", "monorepo", "entire repo", "whole repo", "全量", "large repo", "大型项目")):
        base = 220_000
    elif any(k in text for k in ("重构", "refactor", "架构", "architecture", "模块", "module", "全栈", "full stack")):
        base = 60_000
    elif any(k in text for k in ("单文件", "one file", "typo", "拼写", "小改", "minor")):
        base = 4_000
    if any(k in text for k in ("全仓库重构", "迁移整个", "重写整个", "entire codebase rewrite")):
        base = max(base, 280_000)
    return min(400_000, base + min(4_000, len(goal) * 20))


def _split_requirements(goal: str) -> list[str]:
    raw = [part.strip(" \t-*•") for part in re.split(r"[。；;\n]+", goal)]
    out: list[str] = []
    for part in raw:
        if len(part) >= 4 and part not in out:
            out.append(part)
    return out[:5]


def classify_goal(goal: str, project: str = "", constraints: dict[str, Any] | None = None) -> IntakeResult:
    """Classify a goal into task kind, risk, security/research flags and requirements."""
    goal = (goal or "").strip()
    if not goal:
        raise ValueError("goal must not be empty")

    hits = _keyword_hits(goal)
    kind = _pick_kind(hits)
    text = _norm(goal)

    security_sensitive = hits.get("security", 0) > 0 or kind == "security"
    research_sensitive = hits.get("research", 0) > 0 or kind == "research"
    needs_docs = hits.get("docs", 0) > 0 or kind == "docs"

    high_risk = security_sensitive or any(p in text for p in _HIGH_RISK_PHRASES)
    medium_risk = any(p in text for p in _MEDIUM_RISK_PHRASES)
    risk = "high" if high_risk else ("medium" if medium_risk else "low")

    context_tokens = estimate_context_tokens(goal)
    keywords = [word for words in _KIND_KEYWORDS.values() for word in words if _count_word(text, word)][:20]

    requirements = _split_requirements(goal)
    if research_sensitive:
        requirements.append(_RESEARCH_SAFETY_REQUIREMENT)
    if security_sensitive:
        requirements.append("安全评审必须由与实现不同的 provider 异构复核")
    requirements.append(_TESTS_GREEN_REQUIREMENT)
    requirements.append(_NO_SECRET_REQUIREMENT)
    if risk == "high":
        requirements.append(_HUMAN_MERGE_REQUIREMENT)
    if context_tokens > 200_000:
        requirements.append("长上下文任务：已触发 200K/272K 价格悬崖，规划时优先缓存命中 ≥95%")

    # Deduplicate while preserving order.
    seen: set[str] = set()
    requirements = [r for r in requirements if not (r in seen or seen.add(r))]

    task_types = [kind]
    if security_sensitive and "security" not in task_types:
        task_types.append("security")
    if research_sensitive and "research" not in task_types:
        task_types.append("research")

    base_constraints: dict[str, Any] = {
        "phase": "A",
        "autopilot_level": "suggest",
        "execution_allowed": False,
        "max_concurrency": 3,
        "human_merge_required": True,
        "hard_risk_gate": risk == "high",
        "allow_google_research": False,
        "allowed_files": [],
        "acceptance": [],
    }
    if constraints:
        base_constraints.update(constraints)

    return IntakeResult(
        goal=goal,
        project=project,
        task_kind=_TEMPLATE_KIND.get(kind, "feature"),
        task_types=task_types,
        requirements=requirements,
        constraints=base_constraints,
        risk=risk,
        security_sensitive=security_sensitive,
        research_sensitive=research_sensitive,
        needs_docs=needs_docs,
        context_tokens=context_tokens,
        keywords=keywords,
        source="goal",
    )


def intake_from_goal(goal: str, project: str = "", constraints: dict[str, Any] | None = None) -> IntakeResult:
    """Public entry point for ``pro plan "<goal>"`` and ``POST /api/plan``."""
    return classify_goal(goal, project=project, constraints=constraints)


def intake_from_inbox(ai_hub: Path, project: str = "") -> list[IntakeResult]:
    """Read dated sections from AI-Projects INBOX.md files and classify each one.

    This is optional for Phase A (the CLI/API can pass an explicit goal).  It
    reuses the existing sanitizer parser instead of re-implementing INBOX syntax.
    """
    from .sanitizer import parse_inbox_sections

    root = Path(ai_hub)
    results: list[IntakeResult] = []
    if not root.exists():
        return results

    project_dirs = [root / project] if project else sorted(p for p in root.iterdir() if p.is_dir())
    for pdir in project_dirs:
        inbox = pdir / "INBOX.md"
        if not inbox.exists():
            continue
        try:
            items = parse_inbox_sections(pdir.name, inbox)
        except OSError:
            continue
        for item in items:
            goal = f"{item.title}\n{item.raw_markdown}".strip()
            if not goal:
                continue
            try:
                res = classify_goal(goal, project=pdir.name)
            except ValueError:
                continue
            res.source = "inbox"
            results.append(res)
    return results


def intake_to_prompt(intake: IntakeResult) -> str:
    """Render the structured intake back to a compact, human-readable brief."""
    lines = [f"目标: {intake.goal}", f"类型: {intake.task_kind} · 风险: {intake.risk}"]
    if intake.requirements:
        lines.append("需求:")
        lines.extend(f"- {r}" for r in intake.requirements)
    return "\n".join(lines)
