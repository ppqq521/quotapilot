# QuotaPilot v1.0 GA 就绪审计

- 日期：2026-11-28
- 分支：`release/quotapilot-v1.0-ga`
- 包版本：`2.4.0`
- 产品发布名：QuotaPilot v1.0 GA
- 本地发布门禁：**Linux/WSL GO**；macOS 仅因本机无 Docker 显示预期 NO-GO

## 1. 本地证据

| 项 | 结果 | 证据 |
|---|---|---|
| 全量测试 | **150 项全绿** | `python -m unittest discover -s tests` |
| 核心模块覆盖率 | 全部 ≥80% | executor 82% / verifier 85% / worktree 86% / cockpit 80% / agent_registry 90% |
| 全项目覆盖率 | 72% | CI 门槛 70% |
| 发布工件 | wheel + sdist 构建成功 | `docs/RELEASE-ARTIFACTS.md` |
| wheel 干净安装 | 临时 venv 导入与 CLI 成功 | `docs/RELEASE-ARTIFACTS.md` |
| 通知链路 | Apprise `json://` sink 实际收到 | `docs/RELEASE-SMOKE.md` |
| `/metrics` | loopback 抓取成功，新指标存在 | `docs/RELEASE-SMOKE.md` |
| 沙箱预检（macOS） | 正确 BLOCKED | 本机缺 Docker；预期 |
| 沙箱预检（Linux/WSL） | **ok=true** | Docker 29.1.3 + `quotapilot-sandbox:1.0` + 官方 Paseo 容器 |
| 本地 release gate（macOS 开发机） | NO-GO，唯一 blocking 为 sandbox_preflight | `pro release-gate --json` |
| Linux release gate（WSL Ubuntu） | **GO**，全部 checks 通过 | `docs/RELEASE-LINUX-VERIFICATION.md` |
| 容器化 Paseo Agent | **通过**：官方镜像 + Pi `1.7.0`，run `run-2611282118-8a94`，审批合并 `7dfe7369` | `docs/RELEASE-CONTAINER-E2E.md` |
| Prometheus 实抓 | **UP**，`quotapilot` target + `quotapilot_kill_switch` 查询成功 | `docs/RELEASE-LINUX-VERIFICATION.md` |
| kill switch 真实演练 | **通过**：真跑后 kill、阻断新派发、release 恢复 | `docs/RELEASE-KILL-DRILL.md` |
| 回滚演练 | **通过**：配置 dry-run、SQLite backup、2.3.0 ↔ 2.4.0 wheel | `docs/RELEASE-ROLLBACK-DRILL.md` |

## 2. Workstream 状态

| Workstream | 状态 |
|---|---|
| W1 范围/版本/状态同步 | ✅ 完成 |
| WS-A 真跑闭环 | ✅ 代码完成；宿主 Paseo + Magpie 3 项目 E2E 完成 |
| WS-B 沙箱强制执行 | ✅ 策略、runner、双闸门完成；官方容器实测 `sandbox=ok` |
| WS-C 通知/可观测 | ✅ 通知实测；Prometheus 实抓 UP |
| WS-D 成本台账/学习 | ✅ 预算预留、实耗回写完成；在线学习按 v1.1 |
| WS-E 多机 | ✅ GA 仅发现/预览；跨机真跑 v1.1 |
| WS-F 发布工程 | ✅ CI、coverage、wheel、runbook、release gate 完成；干净环境安装验证完成 |
| WS-G 灰度 | ✅ 3 个真实项目 E2E + 1 个官方容器 E2E；7 天观察交给人类 |

## 3. 仍需人类执行的发布动作

技术门禁已经通过，剩余是发布节奏与人类决策：

1. Alpha/RC 的 7 天观察记录（按 release plan 的日历要求）。
2. 人类 Go/No-Go 决策。
3. 合并 `release/quotapilot-v1.0-ga` 到 `main`、打 `v1.0.0` tag、推送与发布 Notes。

本地已完成的替代证据：

- Docker/WSL、官方 Paseo 容器、Prometheus 实抓、3 个宿主 Paseo 项目、1 个官方容器 E2E、kill/rollback、wheel 安装与版本回滚。

## 4. 人工执行入口

按 [`RELEASE-RUNBOOK.md`](RELEASE-RUNBOOK.md) 执行：

- 构建 `deploy/sandbox-image.Dockerfile`
- 准备容器化 Paseo daemon
- 配置 `~/.config/pro-maximizer/secrets.env`
- 运行 `pro sandbox --json`，必须 `ok=true`
- 配置 Prometheus，确认 target UP
- 在干净 macOS/Linux 安装 wheel
- 运行 3 个真实项目，记录 run_id / SHA / 成本 / 验证输出
- 跑 kill 与 rollback 演练
- 最后运行 `pro release-gate --json`，必须 `ok=true`

## 5. 当前结论

**QuotaPilot v1.0 GA 的技术门禁已 GO：150 项测试全绿、官方容器 Agent 创建通过、容器内 QuotaPilot E2E 完成、Prometheus UP、kill/rollback 通过、WSL release gate 全绿。**

仍留给人类：7 天 Alpha/RC 观察、Go/No-Go、合并 main、打 tag、推送和发布。`release` 分支当前不合并、不 push。
