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

macOS 开发机结果：`ok=false`，缺少 `FLEET_SANDBOX_IMAGE`、`FLEET_SANDBOX_PASEO_HOST`，本机无 Docker；这是预期的 fail-closed 行为。Linux/WSL 官方容器环境 `ok=true`。

## 4. 发布工件

见 [`RELEASE-ARTIFACTS.md`](RELEASE-ARTIFACTS.md)。

## 5. 已完成的部署侧验证

- 官方 Paseo Docker 镜像 + Pi provider 容器 Agent：见 `RELEASE-CONTAINER-E2E.md`
- 真实 Prometheus 抓取：见 `RELEASE-LINUX-VERIFICATION.md` §20
- macOS / Linux 干净安装、升级、卸载：见 `RELEASE-ARTIFACTS.md`
- 3 个真实项目 `assisted` 灰度：见 `RELEASE-MAGPIE-E2E.md`

## 6. Magpie 免费模型冒烟测试

按要求不使用 Codex 额度，使用 Paseo `pi` provider 的 Magpie 免费模型：

- Provider: `pi`
- Model: `magpie/opencode-go/hy4-flash-free`
- Agent ID: `551662ad-13b8-40dc-ad13-cf4ed5ecc018`
- Usage: Input 3624 / Output 16 / Cost `$0`
- 输出：`OK`

另外在 Windows 侧 Paseo 也用同一免费模型完成一次冒烟：

- Agent ID: `8fac64f8-af10-476d-9642-f736bf2afcd6`
- Cost: `$0`
- 模型：`magpie/opencode-go/hy4-flash-free`

结论：Magpie 免费模型可用于测试，未消耗 Codex 额度。
