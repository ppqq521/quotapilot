# AGENTS.md — QuotaPilot 开发指南（供在本仓库工作的 Agent 阅读）

## 项目是什么
**QuotaPilot**（曾用名 Fleet-Hub）：面向 **Google AI Pro / Ultra** 订阅的「多 Agent 自动编排 + 配额/成本感知路由 + 实时额度驾驶舱」。
- Python（≥3.11），运行期零硬依赖；通过 subprocess 编排外部轮子：Paseo、gflow、colab、antigravity-usage、agy-lens、apprise、OpenMausBot。
- 本地驾驶舱：`http://127.0.0.1:7788`（仅 loopback，CSRF+Origin）。

## 当前状态（务必先读）
- **Part A 品牌化已完成**：显示名 `QuotaPilot`；技术标识保持不变（`fleet_hub` 包、`FLEET_*` 环境变量、`pro`/`fleet` CLI、`~/.config/pro-maximizer`、`FleetDB`）。
- **Phase 0 深度调研已完成**：`fleet_hub/deep_research/`（gpt-researcher，懒加载）+ `pro research "<query>"` + `POST /api/research` + `research_reports` 表。
- **Phase A（建议式路由）已在分支 `phase-a-router` 完成**：`pro plan "<goal>" [--json]` · `POST/GET /api/plan` · 驾驶舱「自动编排预览」；只出计划，不执行（`executed=false`）。
- 单测：**110 项全绿**（`python -m unittest discover -s tests -v`；含 `tests/test_phase_a_router.py`）。

## 运行 / 测试
```bash
.venv/bin/python bin/fleet daemon                 # 起驾驶舱 127.0.0.1:7788
.venv/bin/python -m unittest discover -s tests -v # 跑测试
pip install '.[research]'                          # 启用深度调研依赖（gpt-researcher）
pro research "主题" --json                          # 深度调研（用你自己的 provider/本地模型）
```

## 硬约束（务必遵守）
1. **调研只用 gpt-researcher + 自有 provider / 本地模型**；**不要用 Google Gemini/Antigravity/Flow 算力池**（Deep Research 为“双计量”，会扣算力）。
2. **不要擅自全量改技术标识**（`fleet_hub`/`FLEET_*`/CLI/配置目录/`FleetDB`）——本次仅做了显示层改名。
3. **MIT 合规**：保留 `LICENSE` 版权；`CREDITS.md` 与原项目致谢（https://github.com/IMYin/google-ultra-maximizer）不得删除。
4. **安全默认**：自动化默认关闭 / sandbox / dry-run；**合并 main 的权限永久留给人类**；不套用订阅 OAuth（用 API Key/本地）；执行前剔除冲突 `*_API_KEY`；高自治跑容器、禁全通网络（阻 `169.254.0.0/16`）、MCP 白名单。
5. 每步跑测试；新增功能必须配单测；改动前先 `grep` 现有实现，复用而不是重写。

## 架构地图
- `config.py` 配置发现/热加载 · `db.py` SQLite(WAL, tasks/events/quota_ledger/research_reports)
- `telemetry.py` 7 池遥测(agy/colab/flow/gdrive/ai_studio/paid_api) · `burn_advisor.py` 建议 + 路由判决
- `bridges.py` 外部轮子探针（Paseo/OpenMausBot/agy-lens/agent-desktop/apprise）+ Paseo 配对
- `cockpit.py` + `cockpit_ui.py` 本地 HTTP + UI · `daemon.py` 扫描/预热循环
- `worktree.py` 隔离 worktree + Red-Zone hook + 审批合入 · `triage.py` 分诊 + 收割提醒
- `deep_research/` 调研适配层（base + gpt-researcher）· `cli.py` 命令入口

## 下一步路线（详见 `docs/ROADMAP.md`）
- **Phase A**（建议式路由，不执行）：`intake → taskgraph(DAG) → agent_registry(Paseo profiles/models) → router(能力×额度×真实成本)` + 驾驶舱「自动编排预览」。
- **Phase B**：`executor`→Paseo（默认 dry-run）+ `verifier` + 黄区审批 + 成本上限/一键 kill。
- **Phase C**：`scheduler`（配额/非高峰）+ 在线学习校准 + `value_ledger` ROI + 多机舰队。
- **Phase D**（生产化/上线就绪）：真跑 rollout + 沙箱隔离 + `/metrics` 可观测 + 学习闭环实跑 + 多机 + v1.0 发布。
