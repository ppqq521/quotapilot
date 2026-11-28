# QuotaPilot 路线图（ROADMAP）

> 状态：Part A / Phase 0 / A / B / C / D(MVP) 均已合并到 `main`。v1.0 GA 的执行范围、准入、排期与回滚见 [`RELEASE-PLAN.md`](RELEASE-PLAN.md)；Codex 审核见 [`RELEASE-PLAN-REVIEW.md`](RELEASE-PLAN-REVIEW.md)。下列 Phase 细节保留作架构背景，不再表示待办状态。

## 目标与成功标准
一句话项目目标 → 自动 DAG 拆解 → 按 `(任务类型 × 模型 × Harness)` 能力 + 剩余额度 + 真实成本 路由 → Paseo 并行执行 → 独立校验 → 交叉评审 → 人工合并 → 价值台账。
指标：能力命中 ≥90%；单任务成本预测误差 ≤30%；月度“过期未用”额度显著下降；初级用户零配置跑通；自动化默认沙箱+关闭；0 次越界。

## 关键事实/约束（实现时必须遵守）
- **Deep Research 是双计量**：有独立每日“报告次数”，但也计入 5h/周算力池 → 调研默认走 `gpt-researcher`（自有 provider/本地模型），不碰 Google 算力。
- **能力 = 模型 × Harness**（同模型跨 Harness 差可达 21.8pt）；基准用 FrontierSWE V2 / CursorBench / Terminal-Bench 4.0（弃用 SWE-bench Verified/Pro）。
- **真实成本**：`RealCost=[I·(1−h)·W + I·h·R + O·P]/1e6`（h=缓存命中 90–98%）；>200K/272K 上下文悬崖；非高峰折扣。
- **订阅四类计量**归一化为 `go/pace/land/wait` + 影子成本；耗尽溢出开源/本地池；启动前剔除冲突 `*_API_KEY`。
- 扇出防护：单项目并发 worktree 2–3；对 Paseo 子 agent 设 `paseoTools` 限制，禁无界派生。
- Worktree≠沙箱：高自治跑 Docker/E2B/microVM；禁全通网络（阻 `169.254.0.0/16`）；MCP 白名单；三道人审（规格/交叉评审/合并权留人）。

## Phase A — 建议式路由（先做，不执行）
> **状态：已合并 `main`**：`intake/taskgraph/agent_registry/router/planner` + `POST/GET /api/plan` + 驾驶舱「自动编排预览」+ `pro plan`；恒为 `suggest`，响应里 `executed=false`。`FLEET_PROFILE_MAP` 形如 `implement=claude/claude-sonnet-5-5`（按任务类型的软偏好，硬约束仍优先）。
新增模块：
- `fleet_hub/intake.py`：目标→结构化需求（读 INBOX / `pro plan "<goal>"`）。
- `fleet_hub/taskgraph.py`：拆为 DAG（节点含 `type/难度/依赖/验收命令/可改文件白名单`），环检测。
- `fleet_hub/agent_registry.py`：从 Paseo 拉 `list_providers/list_models/list_profiles`（读 profiles 的 When-to-use notes）构建能力矩阵，键 `(task_type, model, harness)`，先验 + 历史反馈。
- `fleet_hub/router.py`：纯函数打分 `score=w_fit·能力 + w_burn·(过期紧迫) − w_cost·RealCost·影子惩罚 + w_speed·时延 − 惩罚`；约束：成本上限/并发/`protect` 池/高风险硬门槛/security 强制异构评审。
- Cockpit：`POST /api/plan` 返回 `{dag, assignments, est_cost, rationale[]}`；UI「自动编排预览」面板（可编辑、逐项“为什么选它”、预算影响）。**只出计划，不执行。**
- CLI：`pro plan "<goal>" [--json]`。
- 测试：taskgraph 拓扑/环检测；router 打分与约束；`RealCost` 公式与悬崖。
- 验收：3 个真实小项目产出合理 DAG+分工+成本预估。

## Phase B — 半自动执行
- `fleet_hub/executor.py`：调 Paseo `create_agent`（provider/model/profile、worktree、`notifyOnFinish`）；**默认 dry-run**，真跑需开关 + 成本上限；支持 cancel/kill。
- `fleet_hub/verifier.py`：独立验收（测试/构建/lint）；借鉴 `/goal`：未过校验不判完成；失败 `由廉入奢`降级链（≤3 级）、限次防死循环。
- 审批：跑完进黄区审批（复用 `worktree.py`/`approval_md.py`），合并权留人。
- 测试：executor dry-run 正确生成 Paseo 调用；预算闸门拒绝超限；CSRF/Origin。
- 验收：dry-run 生成正确派发；auto 无越界。

## Phase C — 全自动 + 学习 + 多机
- `fleet_hub/scheduler.py`：按配额/非高峰/5h 窗口用 Paseo `schedules` 驱动；concurrency 上限。
- 在线学习：把公开基准作 LinUCB 先验，用本地“一次过/返工/实耗”反馈更新 `(任务,模型,Harness)` 权重。
- `fleet_hub/value_ledger.py` + 表：产出/成本/ROI 月度报告（Apprise 推送）。
- 多机：Paseo `host` 多 daemon + Magpie 代理。
- 验收：月度过期浪费下降、ROI 可视化、无越界。

## Phase D — 生产化 / 上线就绪（承接 Phase C）
> 状态：MVP 已合并 `main`；v1.0 GA 剩余项与准入见 [`RELEASE-PLAN.md`](RELEASE-PLAN.md)。目标：从"能跑"到"敢真用、可观测、可上线"。GA 范围收窄为 macOS/Linux 单机、显式 `assisted`、强制沙箱、人工合并；真 `auto` / 多机 / 在线学习 / Grafana / Windows 进入 v1.1。
交付：
1) **真跑 rollout**：`assisted/auto` 按项目灰度；黄区审批 UI 完整闭环（计划→派发→校验→审批→合并）。
2) **执行沙箱**：高自治任务落 Docker/E2B/microVM；网络显式域名白名单、阻 `169.254.0.0/16`、MCP/插件签名白名单；执行前剔除冲突 `*_API_KEY`。
3) **可观测/通知**：`/metrics`(Prometheus)、事件化告警（PLAN/ROUTE/VERIFY/ROI）、Apprise 推送。
4) **学习闭环实跑**：LinUCB 在线校准 + 成本模型回归（累积 routing_feedback 数据）。
5) **多机舰队**：Paseo 多 host 实际编排 + `FLEET_PROXY`(Magpie) 代理。
6) **UI/发布**：自动编排+派发+台账+调度可视化整合；发布 v1.0；CI 扩展（Windows、lint、coverage）。
验收：真实项目跑通"计划→派发→校验→审批→合并"；沙箱隔离生效（越界文件/网络被拦）；月度 ROI 报告可见；0 次越权合并/超预算。

## 数据模型（db.py 幂等新增）
`projects_goal, task_graph, assignments, routing_feedback, quota_snapshots, value_ledger`（`research_reports` 已有）。

## 配置项
`FLEET_ROUTER_ENABLED=0`、`FLEET_AUTOPILOT_LEVEL=suggest|assisted|auto`、`FLEET_ROUTER_WEIGHTS`、`FLEET_COST_CAPS`、`FLEET_PROFILE_MAP`、`FLEET_DEEP_RESEARCH_*`、`FLEET_PROXY`(Magpie)。

## 关键来源
Paseo 文档(orchestration/mcp/profiles/schedules)；ACP；gpt-researcher(pip/MCP/REST, assafelovic/gptr-mcp)；FrontierSWE V2/CursorBench/Terminal-Bench 4.0；RouteLLM/TRouter/PILOT；octomind/octobench；Gemini 2026-05 算力计费(Deep Research 双计量)；原项目 https://github.com/IMYin/google-ultra-maximizer (MIT)。
