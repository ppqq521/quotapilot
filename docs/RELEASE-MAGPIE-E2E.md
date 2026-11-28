# QuotaPilot + Magpie 免费模型端到端验证

- 日期：2026-11-28
- 目的：不使用 Codex 额度，验证 QuotaPilot 计划 → 派发 → 真实 Agent → verifier → 人工审批合并链路
- Provider：`pi`
- Model：`magpie/opencode-go/hy4-flash-free`
- 目标仓库：`/tmp/qp-e2e-magpie`（临时测试仓库）
- Run ID：`run-2611281623-86ed`
- Agent ID：`b7ff4b37-086d-44f7-b9bb-55d9334044ca`
- 分支：`bot/3-86ed-impl`
- 已验证 SHA：`7b2dd12d8683302b118dbd93326346cf13307630`
- 合并 SHA：`d22939ad`

## 执行链

1. `pro plan` 生成单节点实现计划，provider=`pi`，model=`magpie/opencode-go/hy4-flash-free`
2. `pro dispatch --run` 真实派发到 Paseo
3. Pi Agent 在 worktree 中创建 `hello.py`：

```python
def greet(name):
    return f"hello {name}"
```

4. 独立 verifier 运行 `python -m unittest discover -s tests -v`，结果通过
5. 任务进入 `AWAITING_APPROVAL`
6. 人工 `pro approve exec-1623-86ed-impl` 按固定 SHA 合并
7. 合并提交：`Merge bot/3-86ed-impl @ 7b2dd12d (approved via QuotaPilot by cli)`

## 成本与额度

- Paseo agent LastUsage CostUsd：`0`
- QuotaPilot RealCost 估算：`$0.00716`（影子估算，不是 Codex 扣费）
- 未使用用户 Codex 额度

## 说明

本批 3 个项目使用宿主机 Paseo，属于模型/流水线 E2E。容器化 Paseo + Pi provider 已由官方 `ghcr.io/getpaseo/paseo:latest` 子镜像验证通过，见 `RELEASE-CONTAINER-E2E.md`。

## 3 个项目批次

| 项目 | Run ID | Agent ID | 已验证 SHA | 合并 SHA | 结果 |
|---|---|---|---|---|---|
| 1 | `run-2611281623-86ed` | `b7ff4b37-086d-44f7-b9bb-55d9334044ca` | `7b2dd12d` | `d22939ad` | 通过 |
| 2 | `run-2611281644-05b4` | `3599af35-1f99-44c5-93d7-b8a69967a8c8` | `6710e901` | `8b306ac2` | 通过 |
| 3 | `run-2611281645-a72f` | `f98c8301-5268-4e57-b7d4-52d33e5fea3d` | `d479791d` | `2045d088` | 通过 |

三个项目均完成：

1. `pro plan`（Pi/Magpie 免费模型）
2. `pro dispatch --run`
3. Agent 修改 worktree
4. verifier 运行 unittest 通过
5. 人工按固定 SHA 审批合并

说明：本批次使用宿主机 Paseo，`FLEET_SANDBOX_REQUIRED=0` 仅用于免费模型链路验证；不构成 GA 沙箱运行时证据。
