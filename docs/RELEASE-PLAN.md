# QuotaPilot v1.0 GA 上线方案（Codex 审核修订版）

> 本版已按 Codex 对实际代码的审核意见修订。完整审核见 [RELEASE-PLAN-REVIEW.md](RELEASE-PLAN-REVIEW.md)。  
> 目标：把当前「本地可演示、功能骨架完整、默认安全」的 QuotaPilot，做成可对外发布的 **QuotaPilot v1.0 GA**。  
> 原则：不为了上线关闭安全默认。自动化默认仍是 `suggest / dry-run / sandbox`，合并 `main` 的权限永远留给人。

## 实施进度

- W1 完成：`14f5bbb`（计划/审核）、`dae9d8e`（版本、CI、状态同步、W1 边界核查）
- W2/W3 完成：`execute_sandbox()` / `make_sandbox_runner()` / `FLEET_SANDBOX_IMAGE` + `FLEET_SANDBOX_PASEO_HOST` 双闸门；verifier 沙箱 runner；固定 SHA 审批；跨进程领取；kill 全量对账；预算预留与实耗回写（提交 `86146d5` 至 `877fc25`）
- W4 完成：`/metrics` 新指标已 loopback 实测；通知链路用 `json://` sink 端到端实测成功（见 `docs/RELEASE-SMOKE.md`）；`deploy/prometheus.yml` / `deploy/alerts.yml` 已添加；CI 增加 notify-smoke job；Prometheus 2.45.3 在 WSL 实际抓取 `quotapilot` target 为 UP 且查询到 `quotapilot_kill_switch`（见 `docs/RELEASE-LINUX-VERIFICATION.md`）。
- W5 起步：CI 覆盖 `release/**`；coverage 门槛 70%（核心模块 80% 目标部分达成）；`build` job 构建 sdist/wheel、校验元数据并上传 artifact；本地已用 wheel 在临时 venv 干净安装验证（见 `docs/RELEASE-ARTIFACTS.md`）
- W5 新增：`pro sandbox` 预检命令，检查 sandbox image、Docker、非本地 Paseo endpoint 与 JSON 可达性；当前本机实测正确返回 BLOCKED（缺 image/host/docker）
- W5 覆盖率：core 模块全部达到 ≥80%（executor 82%、verifier 85%、worktree 86%、cockpit 80%、agent_registry 90%），全项目 72%；CI coverage 门槛 70%
- W5 新增：`pro release-gate` 本地发布门禁，检查版本、发布文档、沙箱预检、wheel 工件、loopback metrics 与 git clean；当前正确返回 NO-GO（沙箱未配置）
- W5 新增：`docs/RELEASE-RUNBOOK.md` 与 `deploy/sandbox-image.Dockerfile`，覆盖容器化 Paseo、沙箱镜像、通知、Prometheus、干净安装、Alpha 灰度、kill/rollback 演练
- 审计：`docs/RELEASE-AUDIT.md` 汇总本地证据与外部阻塞；当前本地 release gate 只差 `sandbox_preflight`
- Linux 验证：WSL Ubuntu 24.04 上 Docker 29.1.3、`quotapilot-sandbox:1.0` 与官方 Paseo 0.18.1 容器已跑通；`pro sandbox --json` 全绿；容器内 QuotaPilot E2E 已完成（run `run-2611282118-8a94`）；Linux release gate 达到 **GO**；见 `docs/RELEASE-LINUX-VERIFICATION.md` 与 `docs/RELEASE-CONTAINER-E2E.md`
- Magpie 免费模型测试：`pi/magpie/opencode-go/hy4-flash-free`、`pi/magpie/workbuddy/hy4flash-free`、`pi/magpie/raccoon/sn-deepseek-v4-1-flash-1017` 均已实测；见 `docs/RELEASE-SMOKE.md` / `docs/RELEASE-CONTAINER-E2E.md`
- Magpie 免费模型测试：`pi/magpie/opencode-go/hy4-flash-free` 在 Mac 与 Windows Paseo 均完成冒烟，CostUsd 0；见 `docs/RELEASE-SMOKE.md`
- Magpie 端到端：`pro plan` → `dispatch --run` → Pi Agent → verifier → 人工按固定 SHA 合并全链路跑通；已连续完成 3 个临时项目（run `run-2611281623-86ed` / `run-2611281644-05b4` / `run-2611281645-a72f`，CostUsd 0）；见 `docs/RELEASE-MAGPIE-E2E.md`
- kill switch 真实演练：`run-2611281830-82b5` 真跑后 kill 成功、阻断新派发、release 后恢复；见 `docs/RELEASE-KILL-DRILL.md`
- 回滚演练：dry-run 恢复可阻断真跑；SQLite `.backup` 恢复通过；版本降级重装已通过（2.3.0 ↔ 2.4.0）；见 `docs/RELEASE-ROLLBACK-DRILL.md`

---

## 修订要点（相对初版）

| 项 | 修订 |
|---|---|
| GA 范围 | 收窄为 **macOS/Linux 单机 + 显式 `assisted` + 强制沙箱 + 人工合并**；真 `auto`、调度真跑、多机派发、在线学习、Grafana、Windows 移到 v1.1 |
| 版本 | 产品发布名 **v1.0 GA**，包版本继续递增为 `2.4.0`，避免 `2.3.0 → 1.0.0` 版本倒退 |
| 沙箱 | 从「策略预览」改为「Agent 与 verifier 的强制执行边界」，所有入口共用 |
| 审批 | 从「分支名合并」改为「已验证固定 SHA 合并」，Agent 无权发起有效审批 |
| kill / 恢复 | 增加跨进程领取、幂等派发、重启对账、停止未确认状态 |
| 成本 | 从「估算 RealCost 闸门」改为「预算预留 + 实际用量对账」 |
| DAG | 多父节点交付必须完整进入子节点，否则拒绝该组合 |
| 调研 | 运行时验证实际 provider/model，拒绝继承 Google 算力配置 |
| 回滚 | 修正 `secrets.env` 优先级、SQLite WAL 备份和版本回滚命令 |
| 灰度 | Alpha 准入用隔离环境证据，3 个真实项目改为 Alpha 退出证据；Alpha/RC 各 7 天 |
| 排期 | W3 设为决策点；W8 发布后监控从实际发布日期起算 |

---

## 0. 当前基线

- 分支：`main`
- 本地最新提交：`2537c77`（尚未 push，`origin/main` 落后 1 个提交）
- 测试源码含 117 个测试方法；此前本地运行 117 项全绿，**候选提交仍需重新实录测试结果**
- 驾驶舱：`http://127.0.0.1:7788`，三页布局、可视化总览、雷达/热力图、DAG 画布已实现
- 已完成：Phase 0 / A / B / C / D(MVP) 全部合并
- 关键未完成项：
  - `sandbox.py` 只能生成 Docker argv 预览，`dry_run=False` 直接报错
  - 实际 `PaseoClient` 与 verifier 仍在宿主机执行
  - 审批按可变分支名合并，未绑定已验证 SHA
  - `advance_run()` 使用进程内 `RLock`，缺跨进程对账
  - kill 只扫描最近 50 条记录，停止失败仍标记 killed
  - 预算主要累计估算 RealCost，缺实际支出对账
  - 调研后端用 `setdefault`，缺运行时拒绝 Google 算力配置的证据
  - `pyproject.toml` 版本为 `2.3.0`
  - CI 只有 Linux/macOS × Python 3.11/3.13 + unittest + bootstrap 语法检查
  - `docs/ROADMAP.md` 仍写 Phase D「未开始」，`AGENTS.md` 仍写 110 测试和 Phase A 分支，双语 README 仍写 v1.0「next」

---

## 1. 上线定义（GA 准入标准）

### 1.1 GA 范围

v1.0 GA 明确承诺：

- 操作系统：**macOS / Linux**
- Python：**3.11 / 3.13**
- 执行模式：`suggest`（默认）与显式开启的 `assisted`
- 执行边界：真实 Paseo 会话中的 Agent、子进程与 verifier 全部进入强制沙箱
- 合并方式：人工审批固定 SHA 后合并
- 多机：仅支持远端发现与规划预览，不支持真实跨机派发
- 学习：默认固定先验；在线学习不进入 GA 承诺
- 通知：至少验证一个受支持通道，默认关闭
- 可观测：loopback `/metrics` 抓取验证 + 基础持久事件/告警，不承诺 Grafana 面板

### 1.2 功能准入

| 能力 | GA 要求 |
|---|---|
| 深度调研 | `pro research` / `POST /api/research` 使用 gpt-researcher + 自有 provider/本地模型；SDK 启动前验证实际 provider/model/endpoint，拒绝 Google Gemini、Antigravity、Flow 和继承配置 |
| 建议式路由 | `pro plan` / `POST /api/plan` 输出 DAG、分工、RealCost、理由，`executed=false` |
| 半自动执行 | `assisted` 模式下真实派发 → 校验 → 黄区审批 → 人工合并全链路跑通 |
| 执行器 | 默认 dry-run；真跑需显式请求、三把锁、kill 未释放检查、有限总预算 |
| Verifier | 未过测试/构建/lint 不判完成；缺失命令、失败、超时均不得进入可合并状态；降级链 ≤3 级；相同失败签名连续两次停止 |
| 沙箱 | 所有真跑入口共用同一强制策略：Agent、子进程、verifier、重试、续跑均不可绕过；网络 deny-by-default；DNS 白名单校验；阻断 `169.254.0.0/16`；MCP/插件白名单；最小环境白名单 |
| 合并权 | Agent / verifier 不可访问审批接口或主仓库推送凭据；人批准的 SHA 就是实际合入 SHA |
| Kill switch | UI 与 CLI 一键 kill 先持久化禁止新派发，再对账全部活跃会话；停止未确认时保留可重试状态 |
| 通知 | 至少一个通道实测投递；事件覆盖 PLAN/ROUTE/VERIFY_FAILED/ROI/APPROVAL_REQUIRED/KILL_ENGAGED |
| 可观测 | `/metrics` 在 loopback 可被抓取；`run_id/node_id/agent_id` 贯穿日志；基础告警事件持久化 |
| 台账 | `pro value` 月度报告能用固定样本核对首次/重复上报、估算与实耗分列；项目筛选与过期浪费统计进 v1.1 |
| 多机 | `paseo host ls` 发现与规划预览；远端 `host_id` 派发被拒绝并给出本地重新规划路径 |

### 1.3 质量准入

- 候选提交全量测试全绿；记录实际提交 SHA、命令与输出
- 核心模块（`executor/sandbox/verifier/router/cockpit/db/metrics/worktree`）逐个达到行覆盖率 ≥80%
- 干净 macOS / Linux 机器从候选工件安装成功，`pro doctor` 必需组件通过
- 3 个真实项目覆盖：成功交付、多节点依赖、失败/停机恢复
- 72 小时稳定性测试必须包含真实任务和故障恢复，不是空转
- 0 次越权合并、0 次实际超预算、0 次重复派发、0 次未对账会话

---

## 2. 分支、版本与发布工件

### 2.1 分支

```bash
git checkout main
git pull --ff-only origin main
git checkout -b release/quotapilot-v1.0-ga
```

发布分支只接受 bugfix；新功能进 `main` 后续版本。发布 PR 由人类审阅合并。

### 2.2 版本策略

- 产品发布名：**QuotaPilot v1.0 GA**
- 包版本：从 `2.3.0` 递增到 **`2.4.0`**
- 不在 `pyproject.toml` 里改成 `1.0.0`，避免版本倒退
- Release Notes 标题写：`QuotaPilot v1.0 GA (package 2.4.0)`

### 2.3 发布工件

```bash
uv build
uv tool install --force ./dist/quotapilot-2.4.0-py3-none-any.whl
pro --help
fleet --help
ultra --help
python -m unittest discover -s tests -v
```

CI 需同时覆盖候选提交和 RC 工件，现有 `push` 工作流只匹配 `main`，需补 `release/*` 分支触发。

---

## 3. Workstream 详细计划

## WS-A — 真跑闭环与审批边界（P0）

**目标**：把 dry-run 路径变成可灰度、可审计、可恢复的真跑闭环。

### 任务

1. `fleet_hub/executor.py`
   - 保留 `dispatch(..., dry_run=True)` 为唯一默认
   - 真跑需要显式请求、三把锁、kill 未释放检查与有限总预算
   - 实际 `PaseoClient` 调用需记录 agent id / session id / workspace id / host / serverId
   - 运行快照当前存 SQLite `meta`，不是独立 `runs` 表；计划与文档按实际结构描述
   - 真实 CLI 使用 `notify=finish` 标签，需在目标 Paseo 版本验证行为
2. 跨进程恢复
   - 用 SQLite 状态领取替代仅靠进程内 `RLock`
   - 派发幂等：记录调用指纹，避免“创建成功但响应丢失”导致重复 agent
   - 重启后对账活跃 run、孤儿 agent 与本地 worktree
3. Kill switch
   - 先持久化禁止新派发
   - 再对账全部活跃会话，不只最近 50 条
   - `stop` 失败时保留 `stop_unconfirmed`，可重试，不直接标记 killed
   - 「解除 Kill」文案改为「允许新派发」
4. 审批边界
   - `fleet_hub/worktree.py`：审批必须绑定已验证 SHA 与待审批状态
   - worktree HEAD 变化后审批失效，必须重新验证
   - 按固定 SHA 合并，不再按可变分支名合并
   - 去掉或明确解释 `[skip ci]`；GA 不允许绕过 CI 证据
   - 事件记录可信审批人身份与时间
   - Agent / verifier 无权访问审批接口、主仓库可写元数据或推送凭据
5. `fleet_hub/cockpit.py`
   - Origin 比较改为解析后的完整来源匹配
   - 增加缺失 Origin、异常 Origin 的写请求测试
6. DAG 交付
   - `_ready()` 等待所有父节点，但 `_launch()` 当前只取第一个父节点 Git 基线
   - GA 必须验证所有父交付均进入子节点输入；合成失败即停
   - 或显式拒绝多父写入组合
7. 预算
   - dispatch 前原子预算预留
   - 跨 run 并发上限
   - 实际用量与预留对账
   - 价格、成本或所需配额不可知时拒绝真跑

### 验收

- 3 个项目分别覆盖：正常交付、多节点依赖、失败与停机恢复
- 写入任务逐项对照约定的测试、构建或 lint
- 保存 Agent ID、估算/实际成本、已验证 SHA、人工决定、最终合并 SHA
- 0 次自动合并、0 次超预算、0 次重复派发、0 次未对账会话

---

## WS-B — 沙箱强制执行（P0）

**目标**：把 `sandbox.py` 从策略预览升级为真实执行边界。

### 任务

1. `fleet_hub/sandbox.py`
   - 新增经审核的 runner adapter
   - `dry_run=False` 不再直接报错，但后端不可用、策略缺失、身份不符时拒绝执行
   - Docker 为 GA 必需；e2b/microVM 移到 v1.1
2. 覆盖范围
   - Paseo daemon 启动的 Agent
   - Agent 子进程
   - verifier 执行的测试/构建/lint
   - 重试、续跑、调度入口
   - CLI 与驾驶舱共用同一闸门
3. 网络策略
   - Docker 默认 `--network=none`
   - 如需模型调用出网，必须走受控出口并校验实际目的地址
   - 白名单域名解析后的公网地址才允许
   - DNS 异常拒绝
   - 阻断 `169.254.0.0/16` 和私网地址
4. 环境与凭据
   - 最小环境变量白名单
   - 只注入本次批准凭据
   - 禁止继承订阅 OAuth、宿主配置和合并凭据
   - 剔除冲突 `*_API_KEY`，审计只记录 key 名不记录值
5. 文件系统与身份
   - `--read-only`、`--cap-drop=ALL`、`--security-opt=no-new-privileges`
   - 主仓库和控制面不可写
   - MCP / 插件必须是 pinned ID + digest

### 验收

- 所有逃逸 fixture 全部拦截
- 允许的出口可用；未允许目的地、私网、`169.254.0.0/16` 被阻
- 沙箱故障时 Agent 与 verifier 均未在宿主机启动
- 真实 Docker runner 至少完成一次最终工件执行

---

## WS-C — 通知、可观测与运维（P1 基础 / P2 完整监控）

**目标**：出问题能看见、能追、能告警。

### 任务

1. 通知
   - 配置一个受支持通道（Apprise 或 Telegram）
   - `pro notify-test` 实测投递成功
   - `fleet_hub/notifier.py` 修正错误提示中的配置路径，实际为 `~/.config/pro-maximizer`
   - 默认仍关闭
2. `/metrics`
   - 当前已读 SQLite，包含任务、run、kill、验证通过与失败及部分 ROI 计数
   - GA 验证 loopback 抓取与事件一致性
   - 远程抓取、鉴权代理、Grafana 面板移到 v1.1
3. 日志
   - `run_id / node_id / agent_id` 贯穿全链路
   - 敏感值不落日志
   - 能从日志重建一次 run 的时间线
4. 服务
   - `pro service install/start/status` 在 macOS launchd 与 Linux systemd 实测
   - 崩溃自动拉起、开机自启、日志轮转
   - 修复通知错误路径

### 验收

- 制造一次验证失败和一次停机，确认持久事件和指标一致
- 一个通知通道实际到达
- 日志脱敏通过
- 服务重启后 run 状态可恢复

---

## WS-D — 成本台账与学习闭环（P1 台账 / P2 学习）

**目标**：成本可核对；学习按证据推进。

### 当前事实

- 已有 `routing_feedback`、SQL 收缩式调整、能力矩阵消费历史反馈
- 已有 `pro value` 月度报告与通知调用
- 没有 LinUCB 或成本回归
- 月报目前只按月汇总，缺少项目筛选和过期浪费统计

### 任务

1. GA 默认固定路由先验；学习功能需显式开启
2. `pro value` 固定样本核对：
   - 首次上报与重复上报不重复计数
   - 估算成本与实际成本分列
   - 缺值时 ROI 显示未知而不是 0
3. v1.1：
   - 按项目筛选
   - 过期浪费统计
   - LinUCB / 成本回归
   - 权重回滚

### 验收

- 固定样本输出可人工复核
- 估算与实耗分列
- v1.1 的「50 条反馈、误差 ≤30%」需定义留出样本、误差分母与零实耗处理，并与固定先验基线比较

---

## WS-E — 多机舰队（P2）

**目标**：GA 只承诺发现与预览。

### 当前事实

- `agent_registry.py` 已有 `host ls` 与远端能力目录读取
- `executor.py` 明确拒绝 `host_id`

### 任务

1. GA：
   - 远端发现与规划预览可用
   - 远端派发请求被明确拒绝，并给出本地重新规划路径
2. v1.1：
   - 真实双 host 派发
   - `host/serverId` 写入运行记录
   - Magpie 代理故障转移
   - 断网一台后另一台继续
   - 原任务对账完成后才允许重试

### 验收

- GA：远端分配被拒，本地可重新规划
- v1.1：真实跨机完成一次派发

---

## WS-F — 发布工程与文档（P1）

**目标**：让外部用户按文档独立安装和使用。

### 任务

1. CI
   - GA 承诺 macOS / Linux × Python 3.11 / 3.13
   - Python 3.12 可选
   - Windows 不在 GA 承诺内；`scheduler.py` 直接导入 `fcntl`
   - 补 `release/*` 分支触发
   - 核心模块覆盖率逐个达标并输出
   - 安全行为测试独立列为门槛
2. 文档
   - `docs/ROADMAP.md`：Phase A 已合并、Phase D MVP 已落地，剩余项标为 v1.1
   - `AGENTS.md`：测试数改为候选提交实际数，Phase A 分支状态改为已合并
   - `README.md` / `README.zh-CN.md`：v1.0 GA 能力边界，移除 Phase D「next」
   - `docs/SETUP-FROM-SCRATCH.md`：安装、升级、卸载、备份恢复
   - `SECURITY.md`：安全默认、权限边界、上报渠道
   - `CHANGELOG.md`：v1.0 GA / package 2.4.0
   - `CREDITS.md`：MIT 与原项目致谢保留
3. 发布工件
   - 候选提交构建 sdist + wheel
   - 干净环境安装
   - 三个 CLI 入口可用
   - 默认配置与旧配置兼容
4. 数据备份
   - SQLite WAL 下不能只 `cp state/fleet.sqlite`
   - 使用：
     ```bash
     sqlite3 state/fleet.sqlite ".backup 'state/fleet.sqlite.bak'"
     ```
     或停写后备份
5. 版本检查
   - 确认源码、sdist、wheel、Release Notes 中版本号一致
   - 确认 MIT 版权与 `CREDITS.md` 原项目致谢保留

### 验收

- 干净机器从候选工件安装成功
- CI 全绿
- 升级与恢复演练成功
- 文档状态与代码一致

---

## WS-G — 灰度发布（P0/P1）

**目标**：逐步放权，避免一次性真跑。

| 阶段 | 范围 | 配置 | 准入 | 退出 |
|---|---|---|---|---|
| Alpha | 本机 + 受控隔离环境 | `assisted`，dry-run=false，沙箱强制 | WS-A/B 的可重复隔离环境测试通过 | 3 个真实项目 + 连续 7 天观察 |
| Beta | 5–10 个受控用户/项目 | 更严成本上限，通知全开 | Alpha 连续 7 天无 P0 | 72h 含真实任务与故障恢复 |
| RC | 公开候选 | 仍 `assisted`，不放真 `auto` | Beta 无越界、无超预算 | 连续 7 天稳定 |
| GA | v1.0 GA tag | 默认 suggest/dry-run/sandbox | Go/No-Go 全过 | 发布后监控 7 天 |

每阶段记录：候选提交、运行数、故障数、观察期、签字人。空转不计稳定性。

---

## 4. Go / No-Go 清单

打 GA tag 前逐项确认：

```text
[ ] 候选提交和工件 SHA 已固定；产品版本 v1.0 GA / 包版本 2.4.0 一致
[ ] macOS/Linux × Python 3.11/3.13 CI 全绿；release/* 触发已验证
[ ] 候选工件在干净机器安装成功；pro/fleet/ultra 三个入口可用
[ ] 默认值和历史配置兼容性通过
[ ] CLI、HTTP、续跑、重试在缺少任一闸门时均拒绝实际派发
[ ] 所有启用的 Agent 与 verifier 均走强制沙箱
[ ] 未验收的 auto、调度真跑、远端派发不可用
[ ] 三个真实项目覆盖成功交付、多节点依赖、失败恢复
[ ] 每次 run 核对预算预留、实际用量、允许的身份与已验证 SHA
[ ] 零越权合并、零实际超额、零重复派发、零未对账会话
[ ] kill 立刻禁止新派发；60 秒内确认本机测试会话停止；超时状态可重试
[ ] 调研负向配置测试通过；自有 provider/本地模型完成一次真实调研
[ ] 运行事件可追溯，敏感值不落日志
[ ] loopback 指标抓取验证通过；承诺的通知通道实际投递成功
[ ] 含真实任务的 72h 稳定性测试通过
[ ] 功能回滚、旧版重装、SQLite 一致性备份恢复演练成功
[ ] README / ROADMAP / AGENTS / SETUP / CHANGELOG / SECURITY / CREDITS 审查通过
[ ] 人类审阅者签署准入并合并发布 PR
```

任意一项未过：No-Go。

---

## 5. 回滚方案

### 5.1 功能级回滚（不换版本）

通过驾驶舱设置页或修改实际配置文件 `~/.config/pro-maximizer/secrets.env`，然后重启服务：

```text
FLEET_ROUTER_ENABLED=0
FLEET_AUTOPILOT_LEVEL=suggest
FLEET_EXECUTOR_DRY_RUN=1
```

注意：`secrets.env` 优先于同名环境变量；已启动服务不会读取终端里的 `export`。驾驶舱点击「一键 Kill」后，再确认新派发已被禁止。

### 5.2 版本级回滚

```bash
uv tool install --force quotapilot==2.3.0
```

或从稳定 tag 重新安装：

```bash
git checkout v1.0.0-rc-stable
uv tool install --force .
```

### 5.3 数据级回滚

升级前：

```bash
sqlite3 state/fleet.sqlite ".backup 'state/fleet.sqlite.bak'"
cp ~/.config/pro-maximizer/secrets.env ~/.config/pro-maximizer/secrets.env.bak
```

恢复时停 daemon、替换文件、重启 daemon。禁止在 WAL 模式下只复制主数据库文件。

### 5.4 安全事件回滚

- 撤销 `FLEET_NOTIFY_URLS` / API Key
- 检查 `routing_feedback` / `runs` / meta 中是否记录敏感值
- 清理日志中的 token/邮箱（隐私模式）
- 发布 hotfix patch 版本（`2.4.1`）

---

## 6. 风险登记

| 风险 | 影响 | 缓解 |
|---|---|---|
| 真跑误合并 main | 高 | 固定 SHA 审批；Agent 无审批权；集成测试断言 |
| 沙箱逃逸或访问 169.254 | 高 | deny-by-default；DNS 校验；逃逸 fixture 全覆盖 |
| 实际成本超预算 | 高 | 预算预留；并发上限；实际用量对账；不可知则拒绝 |
| 跨进程重复派发 | 高 | 状态领取；调用指纹幂等；重启对账 |
| kill 后孤儿会话 | 高 | 全量会话对账；未确认停止保留可重试 |
| DAG 多父丢失改动 | 高 | 验证所有父交付；否则拒绝组合 |
| 调研误用 Google 算力 | 高 | 运行时 provider/model 验证；负向测试；本地模型实测 |
| 版本倒退/回滚失败 | 中 | 包版本递增；候选工件保留；真实恢复演练 |
| 文档与代码不一致 | 中 | Release checklist 强制检查 |
| CI 环境差异 | 中 | macOS/Linux × Python 矩阵；干净机器 smoke test |

---

## 7. 排期（修订版）

| 时间 | 交付与退出条件 |
|---|---|
| **W1** | 冻结单机 `assisted` 范围与版本策略；验证目标 Paseo 版本能否把 Agent、子进程、verifier 放进受控边界；启动候选工件 CI、测试基线与回滚准备 |
| **W2–W3** | 集成真实沙箱、凭据隔离、出网控制、预算预留、固定 SHA 审批；完成跨进程推进、kill、重启对账与 DAG 回归。**W3 结束必须有可重复的真实沙箱集成结果** |
| **W4–W5** | 启动 Alpha，完成 3 个真实项目与连续 7 天观察；并行完成调研验证、干净安装、备份恢复、基础指标与承诺通知通道 |
| **W6** | 受控 Beta；完成含真实任务的 72 小时测试；处理并复验 P0/P1 |
| **W7** | 冻结 RC；连续观察 7 天；任何影响隔离、授权、成本或恢复的修复需重跑相关验收 |
| **W8** | 人类 Go/No-Go、合并发布 PR、构建工件、发 Release Notes、打 tag；发布后一周监控从实际发布日期起算 |

**W3 是排期决策点**：若届时仍无法在真实 Paseo 链路上证明沙箱与凭据边界，应推迟 `assisted` GA。若日期固定，只能发布明确标注的 suggest/dry-run 预览版。

---

## 8. 最终状态目标

发布完成后，用户应当能：

1. 按 README 在干净 macOS/Linux 机器安装 QuotaPilot v1.0 GA（package 2.4.0）
2. 打开驾驶舱看到三页：总览 / 编排 / 台账
3. 用 `pro plan` 只出建议，不执行
4. 显式开启开关后，用 `pro dispatch --run` 在强制沙箱中真跑
5. 通过 verifier 后在黄区由人工按固定 SHA 审批合并
6. 收到关键事件通知，看到 `/metrics` 和 ROI 台账
7. 任意时刻一键 kill 或回滚到 suggest/dry-run 安全默认
8. 明确知道多机真跑、在线学习、Grafana 和 Windows 属于 v1.1，不在 GA 承诺内

这就是 QuotaPilot v1.0 GA 的完整上线状态。
