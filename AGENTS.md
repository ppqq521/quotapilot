# AGENTS.md — QuotaPilot 开发指南（供在本仓库工作的 Agent 阅读）

## 项目是什么
**QuotaPilot**（曾用名 Fleet-Hub）：面向 **Google AI Pro / Ultra** 订阅的「多 Agent 自动编排 + 配额/成本感知路由 + 实时额度驾驶舱」。
- Python（≥3.11），运行期零硬依赖；通过 subprocess 编排外部轮子：Paseo、gflow、colab、antigravity-usage、agy-lens、apprise、OpenMausBot。
- 本地驾驶舱：`http://127.0.0.1:7788`（仅 loopback，CSRF+Origin）。

## 当前状态（务必先读）
- **Part A 品牌化已完成**：显示名 `QuotaPilot`；技术标识保持不变（`fleet_hub` 包、`FLEET_*` 环境变量、`pro`/`fleet`/`ultra` CLI、`~/.config/pro-maximizer`、`FleetDB`）。
- **Phase 0 深度调研已完成**：`fleet_hub/deep_research/`（gpt-researcher，懒加载）+ `pro research "<query>"` + `POST /api/research` + `research_reports` 表。
- **Phase A/B/C/D(MVP) 均已合并 `main`**：建议式路由、半自动执行、价值台账/调度、沙箱策略、`/metrics`、事件通知、学习闭环、多机发现均已落地；真跑沙箱强制执行、审批 SHA 绑定和官方 Paseo 容器 Agent E2E 均已在 v1.0 GA 验证流程中完成。
- **单测**：151 项（v1.0 候选前实测全绿；候选 SHA 与结果记入发布日志）。
- **发布方案**：v1.0 GA 范围、准入、排期与回滚见 `docs/RELEASE-PLAN.md`；Codex 审核见 `docs/RELEASE-PLAN-REVIEW.md`。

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

## 下一步路线（详见 `docs/ROADMAP.md` 与 `docs/RELEASE-PLAN.md`）
- **v1.0 GA（当前）**：macOS/Linux 单机、显式 `assisted`、强制沙箱、人工合并；补齐真跑闭环、Agent/verifier 沙箱边界、固定 SHA 审批、跨进程 kill/恢复、预算预留、调研运行时验证、发布工件与回滚演练。
- **Phase A/B/C/D(MVP)**：能力已落地；以「已有实现 / 已通过真实环境验证 / 预览」三态记录，不再把已合并阶段写成待办。
- **v1.1（GA 后）**：真 `auto`、真实调度触发、多机跨 host 派发、在线学习 LinUCB / 成本回归、Grafana 面板与 Windows 支持。
