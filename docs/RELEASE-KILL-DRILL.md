# QuotaPilot kill switch 真实演练

- 日期：2026-11-28
- Provider：`pi`
- Model：`magpie/opencode-go/hy4-flash-free`
- 执行环境：Mac 宿主机 Paseo（非容器化 Paseo）
- Run ID：`run-2611281830-82b5`
- Agent ID：`3cde4205-9c26-4c2d-bdcd-b9c39b936657`

## 步骤与结果

1. 创建临时仓库 `/tmp/qp-e2e-kill` 与等待任务计划。
2. `pro dispatch --run` 真跑派发：
   - `executed=true`
   - run status：`running`
   - node `wait` status：`running`
3. `pro dispatch --kill --json`：
   ```json
   {
     "ok": true,
     "killed_agents": ["3cde4205-9c26-4c2d-bdcd-b9c39b936657"],
     "unconfirmed_agents": [],
     "errors": [],
     "kill_switch": true
   }
   ```
4. `pro dispatch --status --json`：
   - run status：`killed`
   - node status：`killed`
   - note：`killed by kill switch`
5.  kill 开启期间再次 `--run`：
   - `ok=false`
   - `executed=false`
   - blocker：`kill 开关已开启（先 release）`
6. `pro dispatch --release-kill --json`：
   - `kill_switch=false`
   - `real_run_blockers=[]`

结论：kill switch 的真实派发、停止、阻断新派发与解除流程已通过。  
说明：本次使用宿主机 Paseo，属于 kill 流程证据；容器化 Paseo 下的 kill 仍待 Paseo `create_agent` 问题解决后复测。
