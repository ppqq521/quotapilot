"""Phase A task graph: deterministic DAG decomposition with cycle detection.

Every node carries what a later executor/verifier needs:

- ``type``: task type used by the capability matrix (``spec``/``implement``/...)
- ``difficulty``: 1-5, used to tilt capability scores toward stronger reasoning
- ``depends_on``: DAG edges (a node starts only after its dependencies finish)
- ``acceptance``: concrete, safe commands / checks the verifier must pass
- ``allowed_files``: write whitelist (empty = read-only node)
- ``context_tokens``: projected prompt footprint, used for 200K/272K context cliffs

This module does not execute anything.  It only builds and validates the graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

DEFAULT_ALLOWED_FILES: tuple[str, ...] = (
    "fleet_hub/**/*.py",
    "tests/**/*.py",
    "docs/**/*.md",
)
DEFAULT_TEST_CMD = ".venv/bin/python -m unittest discover -s tests -v"
DEFAULT_ACCEPTANCE: tuple[str, ...] = (DEFAULT_TEST_CMD, "git diff --check")

TASK_TYPES: tuple[str, ...] = (
    "research",
    "spec",
    "implement",
    "test",
    "review",
    "security_review",
    "docs",
    "refactor",
    "infra",
    "data",
    "analysis",
    "bugfix",
)

READ_ONLY_TYPES: frozenset[str] = frozenset({"spec", "review", "security_review", "analysis", "research"})


class GraphError(ValueError):
    """Base class for invalid task graphs."""


class DuplicateNodeError(GraphError):
    pass


class MissingDependencyError(GraphError):
    pass


class CycleError(GraphError):
    """Raised when the task graph contains a dependency cycle."""

    def __init__(self, cycle: list[str]) -> None:
        self.cycle = list(cycle)
        super().__init__("dependency cycle: " + " -> ".join(self.cycle))


@dataclass
class TaskNode:
    id: str
    title: str
    type: str
    difficulty: int = 3
    depends_on: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    allowed_files: list[str] = field(default_factory=list)
    risk: str = "low"
    input_tokens: int = 12_000
    output_tokens: int = 2_000
    context_tokens: int = 12_000
    must_use_pool: str = ""
    rationale: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            raise GraphError("node id must not be empty")
        if self.type not in TASK_TYPES:
            raise GraphError(f"unknown task type: {self.type}")
        self.difficulty = max(1, min(5, int(self.difficulty)))
        self.risk = self.risk if self.risk in ("low", "medium", "high") else "medium"
        self.input_tokens = max(0, int(self.input_tokens))
        self.output_tokens = max(0, int(self.output_tokens))
        self.context_tokens = max(0, int(self.context_tokens))
        self.depends_on = list(dict.fromkeys(self.depends_on))
        self.acceptance = [str(a) for a in self.acceptance]
        self.allowed_files = [str(f) for f in self.allowed_files]
        if self.type in READ_ONLY_TYPES:
            # Defense in depth: read-only tasks never receive a write whitelist.
            self.allowed_files = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "type": self.type,
            "difficulty": self.difficulty,
            "depends_on": list(self.depends_on),
            "acceptance": list(self.acceptance),
            "allowed_files": list(self.allowed_files),
            "risk": self.risk,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "context_tokens": self.context_tokens,
            "must_use_pool": self.must_use_pool,
            "rationale": self.rationale,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskNode":
        if not isinstance(data, dict):
            raise GraphError("node must be an object")
        try:
            node_id = str(data["id"])
            title = str(data.get("title") or node_id)
            node_type = str(data.get("type") or "implement")
        except KeyError as exc:
            raise GraphError(f"node missing field: {exc}") from exc
        deps = data.get("depends_on") or data.get("deps") or []
        if not isinstance(deps, list):
            raise GraphError(f"node {node_id}: depends_on must be a list")
        return cls(
            id=node_id,
            title=title,
            type=node_type,
            difficulty=int(data.get("difficulty", 3) or 3),
            depends_on=[str(d) for d in deps],
            acceptance=[str(a) for a in (data.get("acceptance") or [])],
            allowed_files=[str(f) for f in (data.get("allowed_files") or [])],
            risk=str(data.get("risk") or "low"),
            input_tokens=int(data.get("input_tokens", 12_000) or 12_000),
            output_tokens=int(data.get("output_tokens", 2_000) or 2_000),
            context_tokens=int(data.get("context_tokens", data.get("input_tokens", 12_000)) or 12_000),
            must_use_pool=str(data.get("must_use_pool") or ""),
            rationale=str(data.get("rationale") or ""),
        )


@dataclass
class TaskGraph:
    goal: str
    project: str = ""
    nodes: list[TaskNode] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def node(self, node_id: str) -> TaskNode | None:
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    @property
    def node_ids(self) -> list[str]:
        return [n.id for n in self.nodes]

    @property
    def edges(self) -> list[tuple[str, str]]:
        """Return ``(dependency, dependent)`` pairs."""
        return [(dep, n.id) for n in self.nodes for dep in n.depends_on]

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "project": self.project,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [list(e) for e in self.edges],
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskGraph":
        if not isinstance(data, dict):
            raise GraphError("graph must be an object")
        raw_nodes = data.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise GraphError("graph.nodes must be a non-empty list")
        nodes = [TaskNode.from_dict(item) for item in raw_nodes]

        # Accept an explicit ``edges`` list as an alternative/adjunct to depends_on.
        for edge in data.get("edges") or []:
            if isinstance(edge, dict):
                dep, dependent = edge.get("from"), edge.get("to")
            elif isinstance(edge, (list, tuple)) and len(edge) == 2:
                dep, dependent = edge[0], edge[1]
            else:
                raise GraphError("edge must be [from, to] or {from, to}")
            target = next((n for n in nodes if n.id == str(dependent)), None)
            if target is None:
                raise GraphError(f"edge target not found: {dependent}")
            if str(dep) not in target.depends_on:
                target.depends_on.append(str(dep))

        graph = cls(
            goal=str(data.get("goal") or ""),
            project=str(data.get("project") or ""),
            nodes=nodes,
            warnings=[str(w) for w in (data.get("warnings") or [])],
        )
        return graph


def _node(
    *,
    node_id: str,
    title: str,
    node_type: str,
    difficulty: int,
    depends_on: Iterable[str] = (),
    acceptance: Iterable[str] = (),
    allowed_files: Iterable[str] = (),
    risk: str = "low",
    input_tokens: int = 12_000,
    output_tokens: int = 2_000,
    context_tokens: int = 12_000,
    rationale: str = "",
) -> TaskNode:
    return TaskNode(
        id=node_id,
        title=title,
        type=node_type,
        difficulty=difficulty,
        depends_on=list(depends_on),
        acceptance=list(acceptance),
        allowed_files=list(allowed_files),
        risk=risk,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        context_tokens=context_tokens,
        rationale=rationale,
    )


def _base_graph(
    intake: Any,
    *,
    allowed_files: list[str] | None,
    acceptance: list[str] | None,
) -> tuple[list[TaskNode], list[TaskNode], list[str]]:
    """Build the non-optional spine for the intake kind."""
    kind = getattr(intake, "task_kind", "feature")
    ctx = int(getattr(intake, "context_tokens", 12_000) or 12_000)
    risk = getattr(intake, "risk", "low")
    sec = bool(getattr(intake, "security_sensitive", False))
    research = bool(getattr(intake, "research_sensitive", False))
    docs = bool(getattr(intake, "needs_docs", False))
    read_only: list[str] = []
    writable = list(allowed_files) if allowed_files is not None else list(DEFAULT_ALLOWED_FILES)
    test_accept = list(acceptance) if acceptance else list(DEFAULT_ACCEPTANCE)
    test_files = [f for f in writable if f.startswith("tests/")] or ["tests/**/*.py"]
    docs_files = [f for f in writable if f.startswith("docs/")] or ["docs/**/*.md"]
    warnings: list[str] = []

    def spec_node() -> TaskNode:
        return _node(
            node_id="spec",
            title="拆解规格、风险与验收标准",
            node_type="spec",
            difficulty=2,
            acceptance=["人工确认验收标准与可改文件白名单"],
            input_tokens=8_000,
            output_tokens=2_000,
            context_tokens=min(ctx, 32_000),
            risk=risk,
            rationale="先把目标拆成可验收的规格，避免执行期范围漂移。",
        )

    def implement_node(node_id: str = "implement", node_type: str = "implement", title: str = "按白名单实现改动") -> TaskNode:
        return _node(
            node_id=node_id,
            title=title,
            node_type=node_type,
            difficulty=4,
            depends_on=["spec"],
            acceptance=["python -m compileall -q fleet_hub", *test_accept],
            allowed_files=writable,
            risk=risk,
            input_tokens=40_000,
            output_tokens=6_000,
            context_tokens=ctx,
            rationale="实现节点允许写文件，但只限白名单。",
        )

    def test_node() -> TaskNode:
        return _node(
            node_id="test",
            title="补齐并通过验收测试",
            node_type="test",
            difficulty=2,
            depends_on=["implement"],
            acceptance=test_accept,
            allowed_files=test_files,
            risk="medium",
            input_tokens=12_000,
            output_tokens=3_000,
            context_tokens=ctx,
            rationale="独立测试节点保证实现有可重复的验收证据。",
        )

    def review_node(deps: Iterable[str]) -> TaskNode:
        return _node(
            node_id="review",
            title="独立复核差异与回归风险",
            node_type="review",
            difficulty=3,
            depends_on=list(deps),
            acceptance=["git diff --check", "逐项核对验收命令输出"],
            input_tokens=24_000,
            output_tokens=2_000,
            context_tokens=ctx,
            risk=risk,
            rationale="独立 context 复核，避免实现者自证。",
        )

    def security_node(dep: str) -> TaskNode:
        return _node(
            node_id="security_review",
            title="异构安全评审（权限/密钥/注入面）",
            node_type="security_review",
            difficulty=4,
            depends_on=[dep],
            acceptance=[
                "grep -RInE '(api[_-]?key|secret|token)\\s*=' --exclude-dir=.git . | head",
                "由不同 provider 独立复核权限、密钥与注入面",
            ],
            risk="high",
            input_tokens=30_000,
            output_tokens=2_500,
            context_tokens=ctx,
            rationale="安全任务强制异构评审，防止同模型同盲区。",
        )

    def research_node(dep: str | None = None) -> TaskNode:
        return _node(
            node_id="research",
            title="前置调研（自有 provider/本地模型）",
            node_type="research",
            difficulty=3,
            depends_on=[dep] if dep else [],
            acceptance=["报告含 ≥5 条可核查引用", "未调用 Google Gemini/Antigravity/Flow 算力池"],
            input_tokens=50_000,
            output_tokens=8_000,
            context_tokens=min(ctx, 120_000),
            risk="medium",
            rationale="调研硬约束：不碰 Google 算力池。",
        )

    def docs_node(dep: str) -> TaskNode:
        return _node(
            node_id="docs",
            title="更新文档与迁移说明",
            node_type="docs",
            difficulty=2,
            depends_on=[dep],
            acceptance=["markdown 链接可解析", "变更说明与验收命令一致"],
            allowed_files=docs_files,
            input_tokens=8_000,
            output_tokens=4_000,
            context_tokens=min(ctx, 32_000),
            rationale="文档节点只允许改 docs/ 白名单。",
        )

    nodes: list[TaskNode] = []
    optional: list[TaskNode] = []

    if kind == "research":
        nodes.append(research_node())
        nodes.append(
            _node(
                node_id="synthesize",
                title="综合结论与取舍建议",
                node_type="analysis",
                difficulty=3,
                depends_on=["research"],
                acceptance=["输出结论、证据与风险清单"],
                input_tokens=30_000,
                output_tokens=4_000,
                context_tokens=min(ctx, 120_000),
                risk="medium",
                rationale="把调研证据收敛为可执行结论。",
            )
        )
        nodes.append(review_node(["synthesize"]))
        if sec:
            optional.append(security_node("synthesize"))
    elif kind == "docs":
        nodes.append(
            _node(
                node_id="draft",
                title="撰写文档草稿",
                node_type="docs",
                difficulty=2,
                acceptance=["章节结构清晰、示例可运行"],
                allowed_files=docs_files,
                input_tokens=8_000,
                output_tokens=5_000,
                context_tokens=min(ctx, 32_000),
                rationale="文档任务从草稿节点开始。",
            )
        )
        nodes.append(
            _node(
                node_id="verify",
                title="链接/示例校验",
                node_type="test",
                difficulty=1,
                depends_on=["draft"],
                acceptance=["markdown 链接可解析", "示例命令可复制执行"],
                input_tokens=6_000,
                output_tokens=1_500,
                context_tokens=min(ctx, 24_000),
                risk="medium",
                rationale="文档也要可验证，不能只靠人眼。",
            )
        )
        nodes.append(review_node(["draft", "verify"]))
    elif kind == "test":
        nodes.append(
            _node(
                node_id="analyze",
                title="分析缺口与测试策略",
                node_type="analysis",
                difficulty=2,
                acceptance=["列出待覆盖行为与失败用例"],
                input_tokens=16_000,
                output_tokens=3_000,
                context_tokens=ctx,
                rationale="先定位行为缺口，再写测试。",
            )
        )
        nodes.append(
            _node(
                node_id="test",
                title="编写并运行测试",
                node_type="test",
                difficulty=2,
                depends_on=["analyze"],
                acceptance=test_accept,
                allowed_files=test_files,
                input_tokens=16_000,
                output_tokens=5_000,
                context_tokens=ctx,
                risk="medium",
                rationale="测试节点只改 tests/ 白名单。",
            )
        )
        nodes.append(review_node(["test"]))
    elif kind == "bugfix":
        nodes.append(
            _node(
                node_id="reproduce",
                title="复现并定位根因",
                node_type="analysis",
                difficulty=3,
                acceptance=["记录复现步骤或失败测试"],
                input_tokens=24_000,
                output_tokens=3_000,
                context_tokens=ctx,
                rationale="先复现再修，避免猜测式改动。",
            )
        )
        nodes.append(
            _node(
                node_id="fix",
                title="最小修复",
                node_type="bugfix",
                difficulty=4,
                depends_on=["reproduce"],
                acceptance=["python -m compileall -q fleet_hub", *test_accept],
                allowed_files=writable,
                input_tokens=32_000,
                output_tokens=5_000,
                context_tokens=ctx,
                risk=risk,
                rationale="修复限定在最小白名单内。",
            )
        )
        nodes.append(
            _node(
                node_id="test",
                title="回归测试",
                node_type="test",
                difficulty=2,
                depends_on=["fix"],
                acceptance=test_accept,
                allowed_files=test_files,
                input_tokens=12_000,
                output_tokens=3_000,
                context_tokens=ctx,
                risk="medium",
                rationale="修复必须带回归测试。",
            )
        )
        nodes.append(review_node(["fix", "test"]))
        if sec:
            optional.append(security_node("fix"))
    elif kind == "refactor":
        nodes.append(spec_node())
        nodes.append(
            _node(
                node_id="refactor",
                title="小步重构并保持行为不变",
                node_type="refactor",
                difficulty=4,
                depends_on=["spec"],
                acceptance=["python -m compileall -q fleet_hub", *test_accept],
                allowed_files=writable,
                risk=risk,
                input_tokens=60_000,
                output_tokens=8_000,
                context_tokens=ctx,
                rationale="重构必须保持外部行为不变。",
            )
        )
        nodes.append(
            _node(
                node_id="test",
                title="全量回归",
                node_type="test",
                difficulty=2,
                depends_on=["refactor"],
                acceptance=test_accept,
                allowed_files=test_files,
                input_tokens=12_000,
                output_tokens=3_000,
                context_tokens=ctx,
                risk="medium",
                rationale="重构的验收就是全量回归。",
            )
        )
        nodes.append(review_node(["refactor", "test"]))
        if sec:
            optional.append(security_node("refactor"))
    elif kind == "infra":
        nodes.append(spec_node())
        nodes.append(
            _node(
                node_id="infra",
                title="部署/配置改动（仅 dry-run 计划）",
                node_type="infra",
                difficulty=4,
                depends_on=["spec"],
                acceptance=["terraform plan / docker compose config 等 dry-run 通过", *test_accept],
                allowed_files=writable,
                risk="high" if risk == "high" else "medium",
                input_tokens=32_000,
                output_tokens=5_000,
                context_tokens=ctx,
                rationale="基础设施改动默认 dry-run，禁止直连生产。",
            )
        )
        nodes.append(
            _node(
                node_id="test",
                title="配置校验与 dry-run 回归",
                node_type="test",
                difficulty=2,
                depends_on=["infra"],
                acceptance=test_accept,
                allowed_files=test_files,
                input_tokens=12_000,
                output_tokens=3_000,
                context_tokens=ctx,
                risk="medium",
                rationale="基础设施改动先跑 dry-run 与回归。",
            )
        )
        nodes.append(review_node(["infra", "test"]))
        if sec:
            optional.append(security_node("infra"))
    elif kind == "data":
        nodes.append(spec_node())
        nodes.append(implement_node("data", "data", "实现数据管道/查询改动"))
        nodes.append(
            _node(
                node_id="test",
                title="数据断言与回归",
                node_type="test",
                difficulty=2,
                depends_on=["data"],
                acceptance=test_accept,
                allowed_files=test_files,
                input_tokens=12_000,
                output_tokens=3_000,
                context_tokens=ctx,
                risk="medium",
                rationale="数据改动必须带断言/回归测试。",
            )
        )
        nodes.append(review_node(["data", "test"]))
        if sec:
            optional.append(security_node("data"))
    else:  # feature / security / ui
        if research:
            nodes.append(research_node())
            nodes.append(spec_node())
            # Make the spec depend on research only when research exists.
            nodes[-1].depends_on = ["research"]
        else:
            nodes.append(spec_node())
        nodes.append(implement_node())
        nodes.append(test_node())
        nodes.append(review_node(["implement", "test"]))
        if sec:
            optional.append(security_node("implement"))
        if docs:
            optional.append(docs_node("implement"))
        if research:
            warnings.append("目标含调研成分：调研节点走自有 provider/本地模型，不使用 Google 算力池。")
        if sec:
            warnings.append("安全敏感：强制异构 security_review，且合并 main 需人类审批。")

    return nodes, optional, warnings


def decompose(
    goal: str,
    intake: Any = None,
    *,
    max_nodes: int = 6,
    allowed_files: list[str] | None = None,
    acceptance: list[str] | None = None,
) -> TaskGraph:
    """Turn a goal into a small, deterministic DAG.

    Optional nodes (security/docs/research) are kept ahead of the node cap;
    security is *never* dropped for a security-sensitive goal (the cap is exceeded by one
    node, with a warning, if there is no room).
    """
    if intake is None:
        from .intake import intake_from_goal

        intake = intake_from_goal(goal)
    if not goal and getattr(intake, "goal", ""):
        goal = str(intake.goal)

    max_nodes = max(1, min(20, int(max_nodes or 6)))
    nodes, optional, warnings = _base_graph(
        intake,
        allowed_files=allowed_files,
        acceptance=acceptance,
    )

    # Optional priority: security > docs (research is already in the spine for feature).
    optional.sort(key=lambda n: 0 if n.type == "security_review" else 1)
    for extra in optional:
        if len(nodes) < max_nodes:
            nodes.append(extra)
        elif extra.type == "security_review":
            # Security is a hard requirement: replace a droppable docs node or warn.
            docs_idx = next((i for i, n in enumerate(nodes) if n.type == "docs"), None)
            if docs_idx is not None:
                nodes[docs_idx] = extra
            else:
                # Security is a hard requirement: exceed max_nodes by one rather than drop it.
                nodes.append(extra)
                warnings.append(f"max_nodes={max_nodes} 过小，已为强制 security_review 额外增加 1 个节点。")
        else:
            warnings.append(f"max_nodes={max_nodes}，可选节点 {extra.id} 未加入 DAG。")

    graph = TaskGraph(goal=goal, project=getattr(intake, "project", ""), nodes=nodes, warnings=warnings)
    issues = validate(graph)
    if issues:
        raise GraphError("; ".join(issues))
    return graph


def graph_from_dict(data: dict[str, Any]) -> TaskGraph:
    """Module-level helper so planners can round-trip an edited graph."""
    return TaskGraph.from_dict(data)


def validate(graph: TaskGraph) -> list[str]:
    """Return a list of structural problems; empty means valid."""
    issues: list[str] = []
    if not graph.nodes:
        issues.append("graph has no nodes")
        return issues
    seen: set[str] = set()
    for node in graph.nodes:
        if node.id in seen:
            issues.append(f"duplicate node id: {node.id}")
        seen.add(node.id)
    for node in graph.nodes:
        if node.id in node.depends_on:
            issues.append(f"node {node.id} depends on itself")
        for dep in node.depends_on:
            if dep not in seen:
                issues.append(f"node {node.id} depends on unknown node {dep}")
    cycle = detect_cycle(graph)
    if cycle:
        issues.append("dependency cycle: " + " -> ".join(cycle))
    return issues


def detect_cycle(graph: TaskGraph) -> list[str] | None:
    """Return one cycle as ``[a, b, ..., a]`` or ``None``."""
    by_id = {n.id: n for n in graph.nodes}
    color: dict[str, int] = {nid: 0 for nid in by_id}
    stack: list[str] = []

    def dfs(node_id: str) -> list[str] | None:
        color[node_id] = 1
        stack.append(node_id)
        for dep in by_id[node_id].depends_on:
            if dep not in by_id:
                continue
            if color[dep] == 1:
                idx = stack.index(dep)
                return stack[idx:] + [dep]
            if color[dep] == 0:
                found = dfs(dep)
                if found:
                    return found
        stack.pop()
        color[node_id] = 2
        return None

    for node in graph.nodes:
        if color[node.id] == 0:
            found = dfs(node.id)
            if found:
                return found
    return None


def topological_order(graph: TaskGraph) -> list[str]:
    """Kahn topological sort with stable original-order tie-breaking.

    Raises ``DuplicateNodeError`` / ``MissingDependencyError`` / ``CycleError``.
    """
    ids = graph.node_ids
    if len(ids) != len(set(ids)):
        dupes = sorted({nid for nid in ids if ids.count(nid) > 1})
        raise DuplicateNodeError("duplicate node ids: " + ", ".join(dupes))
    known = set(ids)
    for node in graph.nodes:
        for dep in node.depends_on:
            if dep not in known:
                raise MissingDependencyError(f"node {node.id} depends on unknown node {dep}")

    indegree = {n.id: len(n.depends_on) for n in graph.nodes}
    children: dict[str, list[str]] = {nid: [] for nid in ids}
    for node in graph.nodes:
        for dep in node.depends_on:
            children[dep].append(node.id)

    order: list[str] = []
    ready = [nid for nid in ids if indegree[nid] == 0]
    while ready:
        # Stable pick: the earliest node in declaration order.
        ready.sort(key=ids.index)
        current = ready.pop(0)
        order.append(current)
        for child in children[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)

    if len(order) != len(ids):
        cycle = detect_cycle(graph)
        raise CycleError(cycle or ["<unknown>"])
    return order


def waves(graph: TaskGraph) -> list[list[str]]:
    """Group nodes into parallelizable waves (levels) respecting dependencies."""
    order = topological_order(graph)
    by_id = {n.id: n for n in graph.nodes}
    level: dict[str, int] = {}
    for nid in order:
        node = by_id[nid]
        level[nid] = 0 if not node.depends_on else 1 + max(level[d] for d in node.depends_on)
    max_level = max(level.values()) if level else 0
    out: list[list[str]] = [[] for _ in range(max_level + 1)]
    for nid in order:
        out[level[nid]].append(nid)
    return out


def critical_path(graph: TaskGraph) -> list[str]:
    """Return the longest dependency chain (by estimated input tokens)."""
    order = topological_order(graph)
    by_id = {n.id: n for n in graph.nodes}
    best: dict[str, tuple[int, list[str]]] = {}
    for nid in order:
        node = by_id[nid]
        if not node.depends_on:
            best[nid] = (node.input_tokens, [nid])
            continue
        prior = max((best[d] for d in node.depends_on), key=lambda item: item[0])
        best[nid] = (prior[0] + node.input_tokens, prior[1] + [nid])
    return max(best.values(), key=lambda item: item[0])[1] if best else []


# Backwards-friendly alias used by the planner.
build_graph = decompose
