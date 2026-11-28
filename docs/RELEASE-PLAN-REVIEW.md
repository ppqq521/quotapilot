> **历史快照**：以下内容保留 Codex 审核当时的仓库状态与行号；当前测试数、发布门禁与工件以 `AGENTS.md`、`RELEASE-AUDIT.md`、`RELEASE-ARTIFACTS.md` 为准。

## 简短结论

**当前 No-Go。** 建议把 v1.0 GA 定义为 **macOS/Linux 单机、显式开启的 `assisted` 执行、强制沙箱、人工合并**。八周可以作为这个范围的目标。按原计划同时交付 `auto`、多机、在线学习、完整告警和多平台安装，再走完灰度，八周偏紧。

计划把部分已有功能列成待开发，又把若干尚未建立的安全保证写成了验收结论。真正的阻塞是执行隔离、人工合并边界、运行恢复与停机、实际支出控制，以及发布工件和回滚验证。图表、自动调度和跨机试点可以推迟。

本次只读核对了工作树与测试源码，未修改文件，未运行会创建数据库或临时文件的测试。审查时本地 `main` 为 `2537c77`，相对本地 `origin/main` 引用领先一提交，`docs/RELEASE-PLAN.md` 未跟踪。测试源码有 117 个 `test_` 方法，计划中的「117 项全绿」仍需该候选提交的实际测试结果佐证。

## P0 · v1.0 GA 阻塞

| 项目 | 实际代码与修正动作 |
|---|---|
| **沙箱要覆盖 Agent 和 verifier** | `preview_sandbox()` 只生成 Docker argv，网络和白名单判断依赖调用方给出的数据。实际 `PaseoClient` 在宿主机调用 CLI，verifier 也默认在宿主机执行仓库命令。WS-A/B 应合并成一个放行条件。必须确认 **Paseo daemon 启动的 Agent、子进程及 verifier** 都进入受控执行环境。离线任务可用 `--network=none`，模型调用如需出网，则在执行时强制受控出口并校验实际目的地址。后端不可用、策略缺失、MCP 或插件身份不符时拒绝执行。使用最小环境变量白名单，只注入本次批准的凭据，禁止继承订阅 OAuth、宿主配置和合并凭据。CLI、驾驶舱、续跑、重试和调度共用同一闸门。 [sandbox.py](/Users/<user>/quotapilot/fleet_hub/sandbox.py:47) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:79) · [verifier.py](/Users/<user>/quotapilot/fleet_hub/verifier.py:151) |
| **人工合并必须绑定已验证提交** | `approve_task()` 接受 `REVISE_REQUESTED`，仅在 worktree 仍存在时比对其 HEAD，最终按可变分支名合并，并写入 `[skip ci]`。现有接口接收一次审批请求，事件也没有可信的审批人身份。对执行器交付强制校验已验证 SHA、待审批状态及目标基线，变更后重新验证，由人确认后按固定 SHA 合并。撤销审批、worktree 丢失或证据缺失时拒绝。Agent 和 verifier 不得拥有主仓库可写元数据、审批接口访问权或推送凭据。驾驶舱 Origin 比较改为解析后的完整来源匹配，测试缺失及异常 Origin 的写请求。 [worktree.py](/Users/<user>/quotapilot/fleet_hub/worktree.py:147) · [cockpit.py](/Users/<user>/quotapilot/fleet_hub/cockpit.py:98) · [cockpit.py](/Users/<user>/quotapilot/fleet_hub/cockpit.py:584) |
| **补齐跨进程恢复与 kill** | `advance_run()` 使用进程内 `RLock`，在检查 kill 前会轮询并校验，后续派发也没有重验全部开关。默认 CLI 派发只推进一轮，后续靠 `--wait`、`--advance`、驾驶舱或调度继续。kill 只扫描最近 50 个索引记录，`stop` 报错后仍把节点记成 `killed`，release 只解除闸门。WS-A 增加跨进程领取、派发幂等与重启对账，每次新建或重试前重验策略。kill 先持久化禁止新派发，再对账全部活跃会话，停止未确认时保留可重试状态。验收覆盖 CLI/UI 并发推进、创建成功但响应丢失、进程重启、停止失败后重试。把「解除后恢复」改成「允许新派发」。 [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:412) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:582) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:735) · [cli.py](/Users/<user>/quotapilot/fleet_hub/cli.py:597) |
| **把预算承诺落到实际支出** | 三个配置开关之外，真跑还需要显式请求、kill 释放及有限总预算。现有闸门主要累计预计 RealCost，实际成本在结束后另记。CLI 可载入计划文件，派发使用计划携带的成本。应重算或验证计划与各重试档位的可信成本，做原子预算预留、跨 run 并发上限及实际对账。若要承诺「零实际超预算」，首发执行后端必须有可验证的用量和支出边界。价格、成本或所需配额不可知时拒绝真跑。 [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:316) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:458) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:540) · [cli.py](/Users/<user>/quotapilot/fleet_hub/cli.py:367) |
| **验证 DAG 交付，挡住旁路** | `_ready()` 等待所有父节点交付，但 `_launch()` 只从第一个父节点选 Git 基线。多父节点的改动可能根本没进入子任务。WS-A 应验证所有父交付均进入子节点输入，合成失败即停。首发也可显式拒绝尚未支持的多父写入组合。调度需单独收口：`schedule add` 的外部触发器可用 `codex --mode auto` 启动，提示词要求下游 dry-run。建议 GA 仅保留调度预览，真实调度与外部触发器等到同一执行边界验收后再开放。 [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:454) · [scheduler.py](/Users/<user>/quotapilot/fleet_hub/scheduler.py:26) · [scheduler.py](/Users/<user>/quotapilot/fleet_hub/scheduler.py:64) |
| **调研禁用 Google 算力需要运行时证据** | 路由和派发已有 Google 池限制。独立 `gpt-researcher` 后端则直接设置进程级 provider/model 环境，`FAST_LLM` 用 `setdefault`，看不到对有效模型配置的完整拒绝校验。CLI 和 HTTP 应共用受控配置，在 SDK 启动前验证实际生效的模型与端点，隔离继承环境。补拒绝 Google Gemini、Antigravity、Flow 和继承配置的回归测试，以及一次自有 provider 或本地模型实测。 [router.py](/Users/<user>/quotapilot/fleet_hub/router.py:437) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:190) · [gpt_researcher_backend.py](/Users/<user>/quotapilot/fleet_hub/deep_research/gpt_researcher_backend.py:28) |
| **发布版本与回滚要先可演练** | 包的现有版本是 `2.3.0`。在同一分发名上发 `1.0.0` 会形成版本倒退。建议保持包版本递增，将「首个 GA」写进发布说明，或由维护者明确批准并验证版本迁移。回滚命令也有两处实质错误：`secrets.env` 优先于同名环境变量，已启动的服务不会收到终端里的 `export`。数据库启用了 WAL，运行中只 `cp` 主文件无法保证备份一致。按实际配置路径恢复安全开关并重启服务，用 SQLite 一致性备份或停写后备份，保留上一版工件和升级前数据并实地恢复。 [pyproject.toml](/Users/<user>/quotapilot/pyproject.toml:5) · [config.py](/Users/<user>/quotapilot/fleet_hub/config.py:40) · [config.py](/Users/<user>/quotapilot/fleet_hub/config.py:269) · [db.py](/Users/<user>/quotapilot/fleet_hub/db.py:47) |

## P1 / P2 · 逐项修订与验收

以下是对 [发布计划 §0、§3](/Users/<user>/quotapilot/docs/RELEASE-PLAN.md:83) 的建议。P1 随 GA 交付，P2 降到 v1.1。表中的验收阈值是建议采用的发布标准。

| Workstream | 现有描述怎么改 | 可测验收 |
|---|---|---|
| **A · P0/P1 真跑** | 已有 `run/inspect/stop`、worktree 分支、任务与事件落库、黄区卡片和降级策略。`notifyOnFinish=True` 在 MCP **预览**，真实 CLI 使用 `notify=finish` 标签，需用目标 Paseo 版本验证行为。运行快照存 SQLite `meta`，没有计划所称的 `runs` 表。现行策略是相同失败签名连续两次停止，最多三档。最终失败进入 `FAILED`，通过才有合入资格。只读节点可因零改动通过，交付内容仍需人工评阅。 [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:253) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:520) · [verifier.py](/Users/<user>/quotapilot/fleet_hub/verifier.py:276) · [verifier.py](/Users/<user>/quotapilot/fleet_hub/verifier.py:327) · [cockpit_ui.py](/Users/<user>/quotapilot/fleet_hub/cockpit_ui.py:1481) | 三个项目分开覆盖正常交付、多节点依赖、失败与停机恢复。写入任务逐项对照已约定的测试、构建或 lint；必需命令缺失、失败、超时均不得进入可合并状态。保存 Agent ID、实际与估算成本、已验证 SHA、人工决定和最终合并 SHA。 |
| **B · P0 沙箱** | 「真实 Docker 成功一次」「所有逃逸用例」范围太宽。把执行边界、运行时配置和测试矩阵写进计划，覆盖 verifier、重试和续跑。e2b/microVM 属 P2。 [sandbox.py](/Users/<user>/quotapilot/fleet_hub/sandbox.py:59) · [test_phase_d_production.py](/Users/<user>/quotapilot/tests/test_phase_d_production.py:44) | 用最终工件真实执行。验证允许的出口能用，未允许目的地、私网和 `169.254.0.0/16` 被阻，DNS 异常拒绝，未授权 MCP/插件和凭据不可见，主仓库和控制面不可写。沙箱故障时断言 Agent 和 verifier 均未在宿主机启动。 |
| **C · P1 基础运维，P2 完整监控** | `/metrics` 已读 SQLite，含任务、run、kill、验证通过与失败及部分 ROI 计数。计划里「无采集」应明确为缺少外部抓取验证和配套告警。四种事件已有通知映射，审批走独立通知路径，kill 目前写本地事件。`notify_enabled` 由配置推导，不能把未配置写成仓库通用现状。已有 launchd/systemd 入口。把 Grafana、全量告警、远程抓取和服务管理扩展降到 P2。 [metrics.py](/Users/<user>/quotapilot/fleet_hub/metrics.py:8) · [notifier.py](/Users/<user>/quotapilot/fleet_hub/notifier.py:35) · [notifier.py](/Users/<user>/quotapilot/fleet_hub/notifier.py:68) · [service_manager.py](/Users/<user>/quotapilot/fleet_hub/service_manager.py:195) | 用 loopback 抓取一次真实样本，制造一次验证失败和一次停机，确认持久事件和指标一致。用 `run_id/node_id/agent_id` 重建时间线并检查日志脱敏。若 GA 宣传通知，选一个受支持通道实测到达和失败记录，保持安装默认关闭。修正通知报错中的 `~/.config/QuotaPilot` 路径。 |
| **D · P1 成本台账，P2 在线学习** | 已有 `routing_feedback`、SQL 收缩式调整、能力矩阵消费历史反馈，以及 `pro value` 月度报告与通知调用。月报只按月汇总，缺项目筛选和过期浪费统计。没有 LinUCB 或成本回归。反馈保护需提前写明，建议 GA 固定路由先验或显式开启学习。 [value_ledger.py](/Users/<user>/quotapilot/fleet_hub/value_ledger.py:18) · [value_ledger.py](/Users/<user>/quotapilot/fleet_hub/value_ledger.py:53) · [agent_registry.py](/Users/<user>/quotapilot/fleet_hub/agent_registry.py:121) · [router.py](/Users/<user>/quotapilot/fleet_hub/router.py:563) · [cli.py](/Users/<user>/quotapilot/fleet_hub/cli.py:238) | GA 用固定样本核对首次和重复上报、估算与实耗分列、缺值时 ROI 未知。v1.1 再验按项目报告、权重回滚和成本模型。把「50 条、误差 ≤30%」改成有留出样本、按任务类别报告、定义误差分母及零实耗处理，并与固定先验基线比较。 |
| **E · P2 多机** | 已有 `host ls` 与远端能力目录读取，执行器明确拒绝 `host_id`。GA 标为「远端发现与规划预览」，给出本地重新规划路径。双 host 派发、代理故障转移和跨机重试都移出 GA。 [agent_registry.py](/Users/<user>/quotapilot/fleet_hub/agent_registry.py:622) · [executor.py](/Users/<user>/quotapilot/fleet_hub/executor.py:190) | GA 验证远端分配被拒、本地可重新规划。v1.1 在不同主机上实测，记录 host/serverId，断开一台后另一台继续，原任务对账完成后再允许重试。 |
| **F · P1 发布工程，P2 扩平台** | CI 确实只有 Linux/macOS × 3.11/3.13，但还做 bootstrap 语法检查。计划的 Windows 强制准入与可声明不支持互相冲突，`scheduler.py` 还直接导入 `fcntl`。GA 仅承诺经过验证的 macOS/Linux。核心覆盖率若保留 80%，定义为所列模块逐个达标，并在 CI 输出。安全行为测试独立列门槛。 [ci.yml](/Users/<user>/quotapilot/.github/workflows/ci.yml:1) · [scheduler.py](/Users/<user>/quotapilot/fleet_hub/scheduler.py:5) · [pyproject.toml](/Users/<user>/quotapilot/pyproject.toml:22) | 在最终候选提交构建 wheel/sdist，用干净环境安装，检查 `pro/fleet/ultra`、默认配置、驾驶舱与卸载。`pro doctor` 只要求声明为必需的组件通过。用真实旧版数据演练升级和恢复。单列发布分支或 RC 工件的 CI，现有 push 工作流只匹配 `main`。 |
| **G · P0/P1 灰度** | 「3 个项目端到端」同时出现在 Alpha 准入与交付，形成循环。Alpha 准入改为 A/B 的可重复隔离环境测试，三个真实项目改做 Alpha 退出证据。RC 维持 `assisted`。72 小时稳定性必须包含真实运行和故障恢复。 [发布计划 §3 WS-G](/Users/<user>/quotapilot/docs/RELEASE-PLAN.md:286) | 对每阶段写明候选提交、运行数、故障数、观察期和签字人。逐项核对越权合并、沙箱拒绝、预算、重复派发和孤儿会话。没有真实会话与故障样本的空转不计作稳定性验收。 |

基线文档也要同步。`ROADMAP` 仍称 A 待合并、D 未开始，`AGENTS.md` 仍写 110 测试和 Phase A 分支，双语 README 仍把 D 写为下一阶段。建议按能力标示「已有实现」「已通过真实环境验证」「预览」，并记录对应提交。 [ROADMAP.md](/Users/<user>/quotapilot/docs/ROADMAP.md:17) · [AGENTS.md](/Users/<user>/quotapilot/AGENTS.md:8) · [README.md](/Users/<user>/quotapilot/README.md:101) · [README.zh-CN.md](/Users/<user>/quotapilot/README.zh-CN.md:101)

## AGENTS.md 硬约束核对

- **默认关闭、`suggest`、dry-run、沙箱**。计划开头和配置默认值一致。现有沙箱对真跑尚未生效，RC 条件性开放 `auto` 也缺少运行时强制证据。把所有真跑入口共用隔离策略写成放行条件。 [AGENTS.md](/Users/<user>/quotapilot/AGENTS.md:26) · [config.py](/Users/<user>/quotapilot/fleet_hub/config.py:205)
- **调研与凭据**。计划写明不使用 Google 算力，方向一致。验收要覆盖独立调研适配器和实际生效配置，并明确真跑禁止继承订阅 OAuth、剔除冲突 `*_API_KEY`。 [AGENTS.md](/Users/<user>/quotapilot/AGENTS.md:23) · [config.py](/Users/<user>/quotapilot/fleet_hub/config.py:97)
- **技术标识与 MIT**。计划没有要求全量改名。发布验收应保留 `fleet_hub`、`FLEET_*`、CLI、现有配置路径与 `FleetDB` 的兼容性。检查源码、sdist、wheel 与 Release 材料保留适用的 MIT 版权及原项目致谢，尤其是计划尚未列出的 `CREDITS.md`。 [AGENTS.md](/Users/<user>/quotapilot/AGENTS.md:24) · [LICENSE](/Users/<user>/quotapilot/LICENSE) · [CREDITS.md](/Users/<user>/quotapilot/CREDITS.md)
- **合并 main 留给人**。发布 PR 由人类审阅并合并，符合约束。产品内也需要隔离审批权，使 Agent 无法发起有效审批，且人批准的 SHA 就是实际合入的 SHA。新增功能逐项补单测，真实执行证据另列。 [AGENTS.md](/Users/<user>/quotapilot/AGENTS.md:26) · [发布计划 §2](/Users/<user>/quotapilot/docs/RELEASE-PLAN.md:54)

## 修订后的 Go / No-Go

以下为**打 GA tag 前**的门槛。tag、Release Notes 上线和公开下载复核属于通过后的发布动作。

- [ ] 候选提交和工件 SHA 已固定。支持平台与 Python 矩阵全绿，干净机器从候选工件安装成功，三个 CLI 入口可用，默认值和历史配置兼容性通过。
- [ ] CLI、HTTP、续跑及重试在缺少任一闸门时均拒绝实际派发。所有启用的 Agent 与 verifier 走强制沙箱，未验收的 `auto`、调度真跑和远端派发不可用。
- [ ] 三个真实项目覆盖成功交付、依赖和失败恢复。逐次核对预算预留、实际用量、允许的身份与已验证 SHA。零越权合并、零实际超额、零重复派发、零未对账会话。
- [ ] UI 和 CLI 分别演练 kill。建议验收为立刻禁止新派发，60 秒内确认本机测试会话停止；超时则明确显示停止未确认并保留可重试记录。解除后只接受新派发。
- [ ] 调研负向配置测试通过，且自有 provider 或本地模型完成一次真实调研。运行事件可追溯、敏感值不落日志，loopback 指标通过抓取验证，所承诺的通知通道有实际投递证据。
- [ ] 同一候选版本完成含真实任务的 72 小时稳定性测试、功能回滚、旧版重装与数据恢复。文档、版本、发布包及 MIT 致谢审查通过。
- [ ] 人类审阅者签署准入并合并发布 PR。发布前确认最终合并提交与已验证工件的对应关系；若有代码或构建输入变化，重跑受影响的门槛。

## 建议排期

原计划 W6 启动 Alpha，W7 同时排 Beta 和 RC，W8 发布并监控一周。Alpha 和 RC 各需连续七天，另有 Beta 的故障修复与复验，原表缺少足够缓冲。

| 时间 | 交付与退出条件 |
|---|---|
| **W1** | 冻结单机 `assisted` 范围和版本策略。验证目标 Paseo 版本能把 Agent、子进程和 verifier 放进受控边界。并行启动候选工件 CI、测试基线与回滚演练准备。 |
| **W2–W3** | 集成真实沙箱、凭据隔离、出网控制、预算和审批 SHA。完成跨进程推进、kill、重启对账及 DAG 回归。W3 结束必须有可重复的真实沙箱集成结果。 |
| **W4–W5** | 启动 Alpha，完成三个项目和连续七天观察。并行完成调研验证、干净安装、备份恢复、基础指标与承诺的通知通道。 |
| **W6** | 受控 Beta。完成含真实任务的 72 小时测试，处理并复验 P0/P1。 |
| **W7** | 冻结 RC，连续观察七天。任何影响隔离、授权、成本或恢复的修复都要重跑相关验收，再确定 GA 日期。 |
| **W8** | 人工 Go/No-Go、合并与发布。发布后一周的监控从实际发布日期起算。 |

**W3 是排期决策点。** 如果届时仍无法在真实 Paseo 链路上证明沙箱和凭据边界，应推迟 `assisted` GA。若日期固定，可发布明确标注的 suggest/dry-run 预览版。
