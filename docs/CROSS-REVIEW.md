# QuotaPilot v1.0 GA 全量交叉审查

- 日期：2026-11-28
- 基线：`main` @ `98a8a1e` 后的审查轮次
- 范围：`fleet_hub/` 核心模块、`tests/`、`README*.md`、`.github/workflows/ci.yml`、`docs/RELEASE-*.md`、`deploy/*`
- 方法：三路只读审查并行（安全 / 核心正确性 / 发布一致性）+ 本地全量测试、覆盖率、CI 复跑

## 结论

- 全量测试：**151 项全绿**
- 覆盖率：**72%**（核心模块 ≥80% 目标已达成）
- CI：`test` / `build` / `notify-smoke` 均成功
- 发布门禁：Linux/WSL 环境 `pro release-gate --json` 返回 `ok=true`
- 仍需人工决策的安全设计项：审批文件自批风险、共享目录 registry 路径信任、env 黑名单不足

## P0

| # | 状态 | 问题 | 位置 |
|---|---|---|---|
| P0-1 | 已缓解（默认关闭） | `_APPROVAL_CENTER.md` 勾选默认不再触发 approve；改为驾驶舱/`pro approve`，仅 `FLEET_APPROVAL_MD_APPROVE=1` 显式开启兼容路径 | `fleet_hub/approval_md.py:20-45`、`daemon.py:33-34/208` |
| P0-2 | 待人工决策 | `_REGISTRY.md` 的 `local_path` 直接决定合并目标仓库；共享目录被改写可把 merge 导向任意本地仓库 | `daemon.py:69/136-138`、`executor.py:493-495`、`worktree.py:170` |
| P0-3 | 已修复 | `advance_run` 在 cockpit / scheduler / `--advance` 路径未传 `verify_runner` 时，verifier 退回宿主机 `_default_runner`，绕过强制沙箱 | `executor.py:724/675/858` |
| P0-4 | 已修复 | 预算预留忽略 `closed=True` 且 `record_budget_actual` 不释放 reserved，历史运行会永久占满全局额度 | `executor.py:124-170` |

## P1

| # | 状态 | 问题 | 位置 |
|---|---|---|---|
| P1-1 | 待修复 | 实际 `actualCostUsd` 不回写预算对账；未知成本按 0 放行 | `executor.py:596/627/681/771` |
| P1-2 | 待修复 | kill 的 `stop_unconfirmed` 后续不重试，第二次 kill 可能把仍在跑的 agent 标记为 killed | `executor.py:918-937` |
| P1-3 | 待修复 | 跨进程 run claim TTL 60s 小于 verifier timeout 600s，长验证期间可被抢占、重复 finalize/launch | `executor.py:74/734` |
| P1-4 | 已修复 | 空 worktree 路径 `Path("")` 等于当前目录，可能误在主仓库验证 | `executor.py:664-676`、`verifier.py:245-248` |
| P1-5 | 待修复 | git 命令失败时 `git_changed_files` 回退为空，scope 检查 fail-open | `verifier.py:168-184/203-211` |
| P1-6 | 待修复 | 仅 manual acceptance 时回退默认测试并可能误判通过 | `verifier.py:253-296` |
| P1-7 | 待修复 | `approve_task` 不复验验证结果与 `head_sha` 的产物哈希；worktree 缺失时放行 HEAD 等值检查 | `worktree.py:152-226` |
| P1-8 | 待修复 | `scrub_env` 是窄黑名单，`GITHUB_TOKEN`、AWS、Google credentials、notify token 等会透传 | `config.py:97-117` |
| P1-9 | 待修复 | `allowed_files=[]` 时 scope 检查整体短路，`seal_worktree -A` 可提交任意改动 | `verifier.py:203-211`、`executor.py:509-518` |
| P1-10 | 已修复 | 发布 `dist/` 曾是过期构建，SHA256 与文档不一致，且缺少审批身份修复 | `docs/RELEASE-ARTIFACTS.md`、`dist/` |
| P1-11 | 已修复 | 仓库缺 `CHANGELOG.md`，release gate 不检查 | `CHANGELOG.md`、`release_gate.py` |
| P1-12 | 已修复 | 多份发布文档仍写“待完成”，与已完成状态矛盾 | `RELEASE-SMOKE.md`、`RELEASE-MAGPIE-E2E.md`、`AGENTS.md` |

## P2 记录项

- `cockpit` Origin 前缀匹配过宽，缺 Origin 时放行；建议 `urlsplit` 精确比较并在写请求拒绝缺失 Origin。
- `/api/settings` 文本值可含换行，可能注入 `secrets.env`；需拒绝 `\n`/`\r`。
- `sanitizer` 附件路径需强制 `resolve().is_relative_to(specs_root)`。
- Red-Zone pre-push 仅是客户端 hook，`--no-verify` / `FLEET_ALLOW_PUSH=1` 可绕过；不能当作服务端安全边界。
- CI action 使用可变 major tag，建议固定 SHA 并加 `permissions: contents: read`。
- `paseo-official.Dockerfile` 使用 `:latest` 与 root；发布镜像应固定 digest、非 root。
- `apprise` / `gpt-researcher` 版本未固定，建议锁版本。
- cockpit chunked body 无大小上限。
- `RELEASE-ARTIFACTS.md` 仍有本地 venv 路径，建议统一为 `<venv>`。
- 旧品牌 `hero-banner.png` 与 `hero-quotapilot.svg` 已无 README 引用，建议归档/删除。

## 本轮已修复

1. `advance_run` 在 `sandbox_required` 且调用方未传 runner 时强制构造沙箱 runner。
2. `reserve_budget` 跳过 `closed=True` 的预留；`record_budget_actual` 将 `reserved` 归零。
3. `verifier.verify_worktree` 对空 worktree 路径 fail-closed。
4. 增加 `CHANGELOG.md`，并纳入 release gate 必需文档。
5. 发布文档状态统一：SMOKE / MAGPIE-E2E / AGENTS / ROLLBACK-DRILL。
6. 测试数统一为 151；README 图片改为 PNG + 压缩 GIF。

## 需要人工决策

- P0-2/P1-8/P1-9 涉及共享目录权限、环境隔离和任务范围策略，建议在 v1.0 GA 发布前明确设计取舍；不要仅靠文档声明代替。
- P1-1/P1-2/P1-3/P1-5/P1-6/P1-7 属真实运行/资金/合并安全边界，建议下一轮优先修复。
