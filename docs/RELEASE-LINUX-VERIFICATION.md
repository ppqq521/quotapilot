# Linux 部署验证记录（WSL Ubuntu 24.04）

- 日期：2026-11-28
- 目标机：`DESKTOP-S6BEMDV` / WSL2 `Ubuntu-24.04`
- Linux 内核：`6.18.58.1-microsoft-standard-WSL2 x86_64`
- QuotaPilot wheel：`quotapilot-2.4.0-py3-none-any.whl`

## 1. Docker 引擎

WSL 内安装并启动 Docker：

```text
docker version --format '{{.Server.Version}}'
29.1.3
```

`docker run --rm hello-world` 成功。

## 2. 沙箱镜像

构建 `deploy/sandbox-image.Dockerfile`：

```text
Successfully built a8669b1a1d8b
Successfully tagged quotapilot-sandbox:1.0
```

沙箱执行验证：

```bash
docker run --rm --network=none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --user=65534:65534 \
  quotapilot-sandbox:1.0 python -V
```

输出：

```text
Python 3.11.18
```

## 3. 容器化 Paseo daemon

构建 `deploy/paseo-daemon.Dockerfile`：

```text
Successfully tagged quotapilot-paseo:0.18.0
```

启动：

```bash
docker run -d --name quotapilot-paseo -p 6779:6767 \
  -v qp-paseo-data:/data quotapilot-paseo:0.18.0
```

容器信息：

```text
0b08d4e8147eecfe84cd2ddd38c078703391656de63fc81d29a79ddd0757ae5e running=true image=quotapilot-paseo:0.18.0
```

`docker top quotapilot-paseo` 可见：

```text
Paseo Supervisor
Paseo Daemon
node /data/terminal-worker/.../terminal-worker.mjs
```

这证明 Paseo daemon 与 terminal worker 进程运行在容器内。

## 4. QuotaPilot 沙箱预检

在 WSL 安装 wheel 后运行：

```bash
export FLEET_SANDBOX_REQUIRED=1
export FLEET_SANDBOX_IMAGE=quotapilot-sandbox:1.0
export FLEET_SANDBOX_PASEO_HOST=127.0.0.1:6779
pro sandbox --json
```

结果：`ok=true`，所有 checks 通过：

- sandbox_image_configured
- docker_binary
- docker_daemon
- sandbox_image_present
- paseo_host_configured
- paseo_host_non_local
- paseo_binary
- paseo_endpoint_reachable
- paseo_endpoint_json

## 5. 干净安装

```text
/home/allen/qp-venv/lib/python3.12/site-packages/fleet_hub/__init__.py
2.4.0
```

`pro --help`、`fleet --help`、`ultra --help` 均可用。

## 6. 当前限制与下一步

容器化 Paseo daemon 已能启动并暴露 endpoint，但容器内的 provider CLI（claude/codex 等）尚未安装/认证，`paseo status` 显示 `available: false`。

要完成 3 个真实项目 `assisted` 灰度，需要：

1. 在 `quotapilot-paseo` 容器内安装并认证至少一个 provider（codex 或 claude）；
2. 或在 `FLEET_SANDBOX_PASEO_HOST` 上提供已有 provider 的容器化 daemon；
3. 配置 `FLEET_NOTIFY_URLS` 与 Prometheus；
4. 按 `RELEASE-RUNBOOK.md` 执行 3 个项目、kill/rollback 演练，并留下 run_id / SHA / 成本 / 验证输出。

## 7. 完整 release gate（WSL）

在 WSL 的 release 分支克隆中运行：

```text
Release gate: GO
  [ok] package_version: found 2.4.0, expected 2.4.0
  [ok] release_docs: all present
  [ok] sandbox_preflight: all passed
  [ok] package_artifact: quotapilot-2.4.0-py3-none-any.whl
  [ok] metrics_scrape: loopback /metrics returned Prometheus text
  [ok] git_clean: clean
```

这是首次在真实 Linux 环境中让完整本地发布门禁达到 GO。剩余 GA 证据是 provider 可用性、Prometheus 实际抓取、3 个真实项目 Alpha 灰度与 kill/rollback 演练。

## 8. 容器内 Pi provider 现状

已在 `quotapilot-paseo:0.18.0-pi` 镜像中安装 `@earendil-works/pi-coding-agent@1.7.0`，并把 Magpie 配置挂载到 `/root/.pi`：

- `paseo --host=127.0.0.1:6779 status` 显示 `pi: available=true`
- Magpie 通过 `host.docker.internal:3425` 访问

未完成：从 `paseo --host` 发起 `run` 时只返回新 workspace，容器内 agent 列表仍为空，容器日志没有 Pi RPC 错误。该 daemon/agent 创建问题需要继续排查，暂不作为 GA 容器运行时证据。

## 9. Pi 配置修正后的容器状态

已将 Pi 配置正确挂载到容器 `/root/.pi/agent`，容器内：

```text
pi --version -> 1.7.0
paseo status -> pi: available=true
```

`pro sandbox --json` 仍可全绿。  
但 `paseo --host=127.0.0.1:6779 run` 仍只创建 workspace，容器内 agent 列表为空；该问题定位为 Paseo 0.18.0 远程 agent 创建路径，不是 Pi 配置缺失。

## 10. 容器内 Magpie 免费模型权限与直连测试

容器 Pi 使用 `MAGPIE_GATEWAY_KEY_MAC` 时，gateway 允许的模型范围为 `workbuddy/*`、`raccoon/*`、`group/workbuddy`。  
`opencode-go/hy4-flash-free` 会返回 403 `permission_error`。

容器内直连可用模型：

```text
docker exec quotapilot-paseo sh -lc 'HOME=/root pi --provider magpie --model workbuddy/hy4flash-free --print "只回复 OK"'
→ OK
```

结论：容器内 Pi + Magpie 免费模型本身已可用；剩余阻塞是 Paseo 0.18.0 远程 agent 创建接口只创建 workspace、不产生 agent，需继续排查 Paseo 侧。

## 11. Paseo 0.18.1 容器复测

已构建 `quotapilot-paseo:0.18.1-pi`，容器内：

```text
daemonVersion: 0.18.1
pi: available=true
```

`paseo run` 在以下三种路径都只创建 workspace、不产生 agent：

1. Windows CLI 0.18.1 → 容器 0.18.1
2. Mac CLI 0.18.0 → SSH 隧道 → 容器 0.18.1
3. 容器内部 `paseo run` → 本地 daemon 0.18.1

同时容器内直接执行 `pi --provider magpie --model workbuddy/hy4flash-free --print "只回复 OK"` 返回 `OK`。  
因此问题确定为 Paseo 0.18.x 的 `createAgent`/Pi provider 集成，不是 Magpie 模型或 QuotaPilot 配置。

## 12. Paseo MCP 线索

在 Paseo 0.18.x 打包代码中确认存在工具目录 `PASEO_TOOL_CATALOG`，其中包含 `create_agent`、`create_workspace`、`list_agents` 等工具定义。  
但 CLI 层只暴露 `paseo run` / `paseo agent run` 包装器，且该包装器在容器 Pi provider 下停在 workspace 创建阶段。后续排查方向是直接连 Paseo MCP/WS `create_agent` 工具，绕过 CLI `run` 包装器。

## 13. Paseo MCP 直连结果

已确认容器 Paseo 暴露 MCP endpoint：

```text
http://127.0.0.1:6779/mcp/agents
```

`initialize` 与 `tools/list` 均成功，工具列表包含 `create_workspace` 与 `create_agent`。

通过 MCP `tools/call` 调用 `create_workspace` 成功：

```text
workspaceId=wks_ab4e3c68857e2c03
cwd=/data
```

但继续调用 `create_agent` 时，HTTP 连接被远端直接关闭（`RemoteDisconnected`），容器仍存活且日志没有 Pi 错误。  
这进一步确认阻塞位于 Paseo 的 `create_agent` 实现，不是 CLI、workspace 或模型配置。

## 14. MCP create_agent 参数变体

在 Paseo MCP endpoint 上尝试了三种 `create_agent` 参数组合：

1. 无 `workspaceId`，provider `pi/magpie/group/workbuddy`
2. 指定既有 workspace，provider `pi/magpie/group/workbuddy`
3. 指定既有 workspace，provider `pi/magpie/workbuddy/hy4flash-free`

三种均导致连接关闭或重置；后续 MCP 请求也因 daemon 不稳定而 reset。  
结论：`create_agent` 工具在容器/Pi provider 场景下会让 daemon 断开，需 Paseo 侧修复或换版本。

## 15. 稳定镜像复测

为排除本地语音模型解压失败导致的 worker 重启，已在 `deploy/paseo-daemon.Dockerfile` 中加入 `lbzip2`，构建 `quotapilot-paseo:0.18.1-pi-stable`。

复测结果：

- 容器稳定，`lbzip2 2.5` 可用
- `paseo status` 中 `pi: available=true`
- MCP `create_workspace` 成功
- MCP `create_agent` 仍然 `RemoteDisconnected`

结论：`create_agent` 阻塞与语音模型解压无关，稳定镜像也无法解决。

## 16. MCP create_agent 空 prompt 对照

使用空白 `initialPrompt` 时，Paseo MCP 返回工具校验错误：

```text
initialPrompt: initialPrompt is required
```

使用非空 prompt 时，连接被远端关闭。  
这说明 workspace 创建与 MCP 调用链本身可用，崩溃发生在 agent 创建后的初始 prompt 执行路径，指向 Paseo Pi provider 的 RPC/prompt 启动实现。

## 17. MCP create_agent 模型对照补充

- `provider="pi"`（不带模型）被 MCP schema 拒绝，要求必须是 `provider/model`
- `pi/magpie/group/workbuddy`
- `pi/magpie/workbuddy/hy4flash-free`
- `pi/magpie/auto/deepseek-v4.1-flash`

所有合法 provider/model 组合在有初始 prompt 时均触发 `RemoteDisconnected`。  
可确认问题与具体模型 ID 无关，属于 Paseo Pi provider 启动/首次 prompt 路径。

## 18. Codex/Magpie 替代路径

已构建并测试 `quotapilot-paseo:0.18.1-codex-magpie`：

- 安装 `@openai/codex@0.172.0`
- 注入：
  - `OPENAI_BASE_URL=http://host.docker.internal:3425/v1`
  - `OPENAI_API_KEY` / `CODEX_API_KEY` 已设置
- `paseo status` 显示 `codex: available=true`

直接执行：

```bash
codex exec --skip-git-repo-check -m group/workbuddy "Reply OK only"
```

90 秒内无响应，未产生可用输出。说明 Codex CLI 对 Magpie OpenAI-compatible 接口的调用路径不适合作为当前替代方案。

当前容器内已验证可用路径仍是：

```bash
pi --provider magpie --model workbuddy/hy4flash-free --print "..." → OK
```

Paseo 创建 agent 的两条候选路径仍未打通：

- Pi provider：非空 initial prompt 导致 daemon/MCP 连接断开
- Codex provider：CLI 调用 Magpie 代理无响应

## 19. Pi CLI 版本对照

已测试 Pi CLI `1.7.0` 与 `1.6.1`：

- 两者直接调用 Magpie 免费模型均返回 `OK`
- 固定 Pi `1.6.1` 重建容器后，MCP `create_workspace` 仍成功，`create_agent` 仍 `RemoteDisconnected`

结论：Paseo `create_agent` 崩溃与 Pi CLI 版本无关。Dockerfile 恢复 Pi `1.7.0`。

## 20. Prometheus 实际抓取

在 WSL Ubuntu 24.04 安装 Prometheus `2.45.3+ds`，使用自定义配置抓取 QuotaPilot：

```yaml
scrape_configs:
  - job_name: quotapilot
    static_configs:
      - targets: ["127.0.0.1:7788"]
    metrics_path: /metrics
```

启动后实测：

```text
targets: [('quotapilot', 'up', '')]
query quotapilot_kill_switch:
{"status":"success","data":{"resultType":"vector","result":[{"metric":{"__name__":"quotapilot_kill_switch","instance":"127.0.0.1:7788","job":"quotapilot"},"value":[...,"0"]}]}}
```

结论：Prometheus 实际抓取已通过，不再只依赖直接 curl `/metrics`。

## 21. 禁用 thinking 参数测试

尝试通过 MCP `create_agent` 的 `settings.thinkingOptionId=""` 避免 Paseo 向 Pi RPC 传递 `--thinking`：

- 在全新稳定容器（`quotapilot-paseo:0.18.1-pi-stable`、Pi `1.7.0`、fresh volume）中复测
- MCP `initialize`、`tools/list`、`create_workspace` 成功
- `create_agent` 仍 `RemoteDisconnected`

结论：禁用 thinking 参数无法绕过 Paseo Pi provider 的 `create_agent` 崩溃。

## 22. 官方文档定位到根因：必须使用 Paseo 官方 Docker 镜像

外部文档核对：

- [Pi - Paseo Docs](https://paseo.sh/docs/supported-providers/pi)
- [Docker - Paseo Docs](https://paseo.sh/docs/docker)

关键差异：

- 官方镜像是 `ghcr.io/getpaseo/paseo:latest`
- daemon 和 launched agents 以非 root `paseo` 用户运行
- 状态在 `/home/paseo/.paseo`
- agent CLI/凭据在 `/home/paseo`
- 工作区挂载在 `/workspace`
- 官方镜像不内置 agent CLI，需要子镜像安装

按官方文档构建子镜像：

```dockerfile
FROM ghcr.io/getpaseo/paseo:latest
USER root
RUN npm install -g @earendil-works/pi-coding-agent@1.7.0
```

并以非 root `paseo` 用户、官方目录结构运行：

- `/home/paseo/.pi/agent/models.json`
- `/home/paseo/.pi/agent/settings.json`
- `/home/paseo/.pi/agent/auth.json`
- `/home/paseo/.paseo`
- `/workspace`

结果：

```text
container: Up (healthy)
docker exec --user paseo: pi 1.7.0
pi --provider magpie --model workbuddy/hy4flash-free --print "Reply OK only" → OK
paseo status → pi available=true
```

MCP 直连：

- `create_workspace(path=/workspace)` 成功
- `create_agent(provider=pi/magpie/workbuddy/hy4flash-free, initialPrompt=...)` 成功
- Agent ID: `f6f2bf84-19bf-4de6-b757-14b46ab49466`
- status: `idle`
- logs: 用户 prompt 后输出 `OK`

结论：之前 `create_agent` 崩溃是因为自建 Node 镜像不符合 Paseo 官方容器运行模型；改用官方镜像后，容器化 Agent 创建已打通。

## 23. 官方容器下的 QuotaPilot 全链路与最终 release gate

已完成官方 Paseo 容器 + QuotaPilot 端到端：

- 官方镜像 `ghcr.io/getpaseo/paseo:latest`
- 子镜像安装 Pi `1.7.0`
- 容器内非 root `paseo` 用户、`/home/paseo`、`/workspace`
- Run ID：`run-2611282118-8a94`
- Agent ID：`1c7e9582-e7c5-45ac-b862-4461de72e9db`
- Task：`exec-2118-8a94-impl`
- 已验证 SHA：`976d5830dc067071537e3e5813f4de7fc1957ea9`
- 合并 SHA：`7dfe736980c95fe627afa04f04e5a48a82fb613f`

最终 Linux release gate（官方容器环境）：

```text
Release gate: GO
  [ok] package_version: found 2.4.0, expected 2.4.0
  [ok] release_docs: all present
  [ok] sandbox_preflight: all passed
  [ok] package_artifact: quotapilot-2.4.0-py3-none-any.whl
  [ok] metrics_scrape: loopback /metrics returned Prometheus text
  [ok] git_clean: clean
```

说明：此 gate 使用 Linux/WSL 的 Docker、`quotapilot-sandbox:1.0` 和官方 Paseo 容器 endpoint；本机 macOS release gate 因本机无 Docker 仍会显示 sandbox_preflight 失败属于预期。

## 24. `pro release-gate --json` 最终结果

修复 CLI 未加载 `RuntimeSecrets` 的问题后，在 WSL Ubuntu + Docker 29.1.3 + `quotapilot-sandbox:1.0` + 官方 Paseo 容器环境运行：

```json
{
  "ok": true,
  "checks": [
    {"name":"package_version","ok":true,"detail":"found 2.4.0, expected 2.4.0"},
    {"name":"release_docs","ok":true,"detail":"all present"},
    {"name":"sandbox_preflight","ok":true,"detail":"all passed"},
    {"name":"package_artifact","ok":true,"detail":"quotapilot-2.4.0-py3-none-any.whl"},
    {"name":"metrics_scrape","ok":true,"detail":"loopback /metrics returned Prometheus text"},
    {"name":"git_clean","ok":true,"detail":"clean"}
  ],
  "blocking_failures": []
}
```

结论：`pro release-gate --json` 返回 `ok=true`，技术发布门禁 GO。
