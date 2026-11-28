# W1 可行性核查记录：Paseo 沙箱边界

- 日期：2026-11-28
- 分支：`release/quotapilot-v1.0-ga`
- 基线提交：`14f5bbb`（其后 W1 工作未计入此记录）
- Paseo CLI 版本：`0.18.0`

## 核查目标

确认 W1 假设：目标 Paseo 版本能否把 Agent、Agent 子进程和 verifier 放进受控沙箱边界。

## 证据

### 1. Paseo CLI 不提供沙箱参数

`paseo run --help` 与 `paseo agent create --help` 中可见的相关参数只有：

- `--provider` / `--model` / `--mode`
- `--cwd`
- `--env key=value`
- `--host`
- workspace / worktree 相关参数

未发现 `--sandbox`、`--docker`、`--container`、`--network`、`--cap-drop` 或等价的强制执行参数。

结论：**Paseo 0.18.0 本身不提供可验证的容器/网络沙箱边界。**

### 2. QuotaPilot 执行器在宿主机调用 Paseo

`fleet_hub/executor.py`：

- `PaseoClient._exec()` 使用 `subprocess.run()` 调用 `paseo` CLI
- `build_call()` 生成 `paseo run --no-wait --json ...`
- 真跑入口 `dispatch(..., dry_run=False)` 最终仍通过该 CLI 调用

结论：**Agent 进程由宿主机上的 QuotaPilot 发起，Paseo 侧没有强制隔离。**

### 3. Verifier 在宿主机运行命令

`fleet_hub/verifier.py`：

- `run()` 使用 `subprocess.run(argv, cwd=..., env=..., timeout=...)`
- 测试/构建/lint 命令在 worktree 目录中直接由宿主机执行

结论：**verifier 没有进入沙箱。**

### 4. `sandbox.py` 目前只做策略预览

`fleet_hub/sandbox.py`：

- `preview_sandbox()` 生成 Docker argv
- `dry_run=False` 时直接 `raise ValueError("Sandbox execution is unavailable")`
- 域名白名单、169.254 阻断、MCP/插件校验都是策略计算，不是强制执行

结论：**沙箱尚未进入真实执行路径。**

## W1 结论

**无法把 Paseo 0.18.0 视为已满足强制沙箱边界。**

v1.0 GA 不能仅靠 Paseo 的 provider/mode/cwd/env 参数承诺安全执行。必须在 W2–W3 实现 QuotaPilot 侧强制执行层：

1. 包装 Paseo Agent 启动，使 Agent 及其子进程在受控容器中运行；
2. 包装 verifier 命令，使测试/构建/lint 同样在受控容器中运行；
3. CLI、驾驶舱、续跑、重试、调度共用同一闸门；
4. 沙箱不可用、策略缺失、白名单不符时拒绝执行，不允许宿主回退；
5. 最小环境白名单，禁止继承订阅 OAuth 和冲突 `*_API_KEY`。

## 临时放行条件

在强制执行层完成并通过真实 Paseo 链路验证前：

- 保持 `FLEET_AUTOPILOT_LEVEL=suggest`
- 保持 `FLEET_EXECUTOR_DRY_RUN=1`
- 不放开 `assisted` 真跑
- 不开放调度真跑
- 不开放远端派发

## W3 决策点不变

如果在 W3 结束时仍无法证明 Agent、子进程和 verifier 全部进入强制沙箱边界，则按 `RELEASE-PLAN.md` 推迟 `assisted` GA；若日期固定，只能发布明确标注的 suggest/dry-run 预览版。
