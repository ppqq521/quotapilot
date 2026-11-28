# v1.0 GA 冒烟验证记录

- 日期：2026-11-28
- 分支：`release/quotapilot-v1.0-ga`

## 1. 通知通道端到端

命令：

```bash
.venv/bin/python scripts/notify_selftest.py
```

结果：

```text
send_notification ok=True message=Apprise 已推送至 1 个通道
received=1
{"version": "1.0", "title": "QuotaPilot notify self-test", "message": "hello from release check", "attachments": [], "type": "info"}
```

说明：本地 `json://127.0.0.1:<port>` sink 实际收到 Apprise POST，证明通知链路可端到端投递。

## 2. `/metrics` loopback 抓取

驾驶舱启动后实测：

```text
quotapilot_running_runs 0
quotapilot_unconfirmed_stops 0
quotapilot_active_run_claims 0
quotapilot_budget_active_reservations 0
quotapilot_budget_reserved_usd 0.0
quotapilot_budget_actual_usd 0.0
```

## 3. 沙箱预检

```bash
.venv/bin/python bin/fleet sandbox --json
```

当前结果：`ok=false`，缺少 `FLEET_SANDBOX_IMAGE`、`FLEET_SANDBOX_PASEO_HOST`，本机无 Docker。这是正确的 fail-closed 行为。

## 4. 发布工件

见 [`RELEASE-ARTIFACTS.md`](RELEASE-ARTIFACTS.md)。

## 5. 仍待部署侧完成

- 真实 Docker/容器化 Paseo daemon 与 Agent 运行时证据
- 真实 Prometheus 抓取与告警触发
- macOS/Linux 干净机器安装与升级/卸载演练
- 3 个真实项目 `assisted` 灰度
