# QuotaPilot v1.0 GA 就绪审计

- 日期：2026-11-28
- 分支：`release/quotapilot-v1.0-ga`
- 包版本：`2.4.0`
- 产品发布名：QuotaPilot v1.0 GA
- 本地发布门禁：**NO-GO（仅剩沙箱部署环境）**

## 1. 本地证据

| 项 | 结果 | 证据 |
|---|---|---|
| 全量测试 | **145 项全绿** | `python -m unittest discover -s tests` |
| 核心模块覆盖率 | 全部 ≥80% | executor 82% / verifier 85% / worktree 86% / cockpit 80% / agent_registry 90% |
| 全项目覆盖率 | 72% | CI 门槛 70% |
| 发布工件 | wheel + sdist 构建成功 | `docs/RELEASE-ARTIFACTS.md` |
| wheel 干净安装 | 临时 venv 导入与 CLI 成功 | `docs/RELEASE-ARTIFACTS.md` |
| 通知链路 | Apprise `json://` sink 实际收到 | `docs/RELEASE-SMOKE.md` |
| `/metrics` | loopback 抓取成功，新指标存在 | `docs/RELEASE-SMOKE.md` |
| 沙箱预检 | 正确 BLOCKED | 缺 image / Docker / non-local Paseo host |
| 本地 release gate（macOS 开发机） | NO-GO，唯一 blocking 为 sandbox_preflight | `pro release-gate --json` |
| Linux release gate（WSL Ubuntu） | **GO**，全部 checks 通过 | `docs/RELEASE-LINUX-VERIFICATION.md` |
| Prometheus 实抓 | **UP**，`quotapilot` target + `quotapilot_kill_switch` 查询成功 | `docs/RELEASE-LINUX-VERIFICATION.md` |
| kill switch 真实演练 | **通过**：真跑后 kill、阻断新派发、release 恢复 | `docs/RELEASE-KILL-DRILL.md` |
| 回滚演练 | **通过**：配置 dry-run、SQLite backup、2.3.0 ↔ 2.4.0 wheel | `docs/RELEASE-ROLLBACK-DRILL.md` |

## 2. Workstream 状态

| Workstream | 状态 |
|---|---|
| W1 范围/版本/状态同步 | ✅ 完成 |
| WS-A 真跑闭环 | ✅ 代码完成；真实项目灰度待部署侧 |
| WS-B 沙箱强制执行 | ✅ 策略、runner、双闸门完成；运行时证明待部署侧 |
| WS-C 通知/可观测 | ✅ 本地通知与 metrics 实测；Prometheus 实抓待部署侧 |
| WS-D 成本台账/学习 | ✅ 预算预留、实耗回写完成；在线学习按 v1.1 |
| WS-E 多机 | ✅ GA 仅发现/预览；跨机真跑 v1.1 |
| WS-F 发布工程 | ✅ CI、coverage、wheel、runbook、release gate 完成；干净机器安装待部署侧 |
| WS-G 灰度 | ⏳ 需真实 Docker/Paseo 环境与 3 个项目 |

## 3. 本地无法完成的外部前置条件

以下条件在当前开发机不存在，无法由代码修改替代：

1. **Docker/容器运行时**：本机 `docker` 不存在。
2. **容器化 Paseo daemon**：本机只有宿主 Paseo；不能用 `127.0.0.1:6767` 冒充。
3. **Prometheus 服务**：当前只验证了 `/metrics` 文本，未启动 Prometheus server 抓取与告警。
4. **第二台干净 macOS/Linux 机器**：未做跨机安装、升级、卸载与恢复演练。
5. **3 个真实项目**：未做 `assisted` 灰度、真实验证、人工审批合并与 kill/rollback 演练。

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

**本地实现、测试、工件、文档和门禁已就绪；GA 签署被外部部署环境阻塞。**

在 `pro sandbox --json` 返回 `ok=true`、Prometheus 实抓成功、干净安装和 3 个真实项目证据齐全之前，不应打 `v1.0.0` tag，也不应合并发布分支到 `main`。
