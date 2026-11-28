# QuotaPilot v1.0 GA 部署与验收运行手册

> 本手册覆盖 `pro release-gate` 之外、必须由部署侧完成的步骤。每一步都要求留下命令、输出、SHA 或截图作为证据。

## 0. 前置条件

- macOS 或 Linux 主机（GA 不支持 Windows）
- Python 3.11 / 3.13
- Docker Engine 可用
- 已安装 `pro` / `fleet` / `ultra`
- 可访问一个**容器化的 Paseo daemon**；不允许把 `FLEET_SANDBOX_PASEO_HOST` 指向本机默认 daemon

## 1. 构建沙箱镜像

```bash
docker build -f deploy/sandbox-image.Dockerfile -t quotapilot-sandbox:1.0 .
docker image inspect quotapilot-sandbox:1.0 --format '{{.Id}}'
```

证据：镜像 ID、构建日志。

## 2. 准备容器化 Paseo daemon

要求：

- Paseo daemon 运行在容器内
- Agent 子进程由该容器化 daemon 启动
- QuotaPilot 只通过 `FLEET_SANDBOX_PASEO_HOST` 访问它
- 该 endpoint 不能是 `127.0.0.1:6767` / `localhost:6767`

记录：

- 容器 ID / image digest
- 启动命令
- daemon 健康检查输出
- 证明 Agent 子进程位于容器内的证据（容器内 `ps`、cgroup 或宿主 `docker exec` 输出）

## 3. 配置 QuotaPilot

编辑 `~/.config/pro-maximizer/secrets.env`：

```text
FLEET_SANDBOX_REQUIRED=1
FLEET_SANDBOX_IMAGE=quotapilot-sandbox:1.0
FLEET_SANDBOX_PASEO_HOST=<container-paseo-host:port>
FLEET_SANDBOX_ALLOWED_DOMAINS=
FLEET_SANDBOX_ALLOWED_MCP=
FLEET_SANDBOX_ALLOWED_PLUGINS=
FLEET_NOTIFY_URLS=<apprise-url>
```

重启服务：

```bash
pro service restart
```

## 4. 沙箱预检

```bash
pro sandbox --json
```

通过标准：`ok=true`，所有 checks 为 ok。
失败时禁止继续。

证据：完整 JSON 输出。

## 5. 通知验证

```bash
pro notify-test
```

或使用本地 sink：

```bash
python scripts/notify_selftest.py
```

通过标准：实际收到通知。
证据：发送命令、接收端截图/日志。

## 6. 指标与告警

启动 Prometheus（使用 `deploy/prometheus.yml` 与 `deploy/alerts.yml`），确认：

- `quotapilot` target 为 UP
- `/metrics` 返回 `quotapilot_kill_switch` 等指标
- 触发一次测试告警（例如临时把 kill switch 设为 1）

证据：Prometheus targets 页面、告警截图。

## 7. 发布门禁

```bash
pro release-gate --json
```

通过标准：`ok=true`，无 blocking failures。

## 8. 干净机器安装

在干净 macOS / Linux 机器：

```bash
uv tool install ./dist/quotapilot-2.4.0-py3-none-any.whl
pro --help
fleet --help
ultra --help
pro doctor
pro service install
pro service status
```

再验证卸载与旧版本升级：

```bash
uv tool install --force quotapilot==2.3.0
uv tool install --force ./dist/quotapilot-2.4.0-py3-none-any.whl
```

证据：命令输出、版本号、服务状态。

## 9. Alpha 灰度：3 个真实项目

对每个项目执行同一套流程：

```bash
pro plan "<goal>" --json
pro dispatch --plan-file <plan-file> --dry-run
pro dispatch --plan-file <plan-file> --run
pro value
```

要求：

- `FLEET_AUTOPILOT_LEVEL=assisted`
- 沙箱强制生效
- 成本上限有效
- verifier 通过后才进入黄区
- 人工按固定 SHA 审批合并
- 记录 run_id、agent_id、实际成本、验证输出、审批人、合并 SHA

每个项目至少覆盖一种场景：

1. 正常成功交付
2. 多节点依赖
3. 失败与停机恢复

## 9.1 使用 Magpie 免费模型测试（不消耗 Codex 额度）

```bash
export FLEET_PROFILE_MAP='analysis=pi/magpie/opencode-go/hy4-flash-free,test=pi/magpie/opencode-go/hy4-flash-free,review=pi/magpie/opencode-go/hy4-flash-free,implement=pi/magpie/opencode-go/hy4-flash-free'
export FLEET_ROUTER_EXCLUDE_PROVIDERS='codex,claude,antigravity'
pro plan "<goal>" --json
pro dispatch --plan-file <plan-file> --dry-run
```

确认计划中的 `provider` 为 `pi`、`model` 为 `magpie/opencode-go/hy4-flash-free`，并且 `LastUsage.CostUsd` 为 0。

## 10. Kill 演练

```bash
pro dispatch ... --run
# 驾驶舱点击一键 Kill 或：
pro route kill
```

验证：

- 新派发立刻被阻断
- 60 秒内确认测试会话停止
- 未确认停止显示为 `killed_pending_stop`
- release 后只允许新派发

证据：截图、run 状态、agent 状态。

## 11. 备份与回滚演练

```bash
sqlite3 state/fleet.sqlite ".backup 'state/fleet.sqlite.bak'"
cp ~/.config/pro-maximizer/secrets.env ~/.config/pro-maximizer/secrets.env.bak
```

演练：

- `FLEET_EXECUTOR_DRY_RUN=1` 回滚后真跑被阻
- `uv tool install --force quotapilot==2.3.0` 回滚成功
- 恢复 SQLite 备份成功

## 12. GA 签署

只有以下全部满足才可打 tag：

- `pro release-gate --json` → `ok=true`
- `pro sandbox --json` → `ok=true`
- 3 个真实项目全部留下证据
- kill/rollback 演练通过
- Prometheus 与通知实测通过
- 人类审阅者签字

详见 [`RELEASE-PLAN.md`](RELEASE-PLAN.md) 的 Go/No-Go 清单。
