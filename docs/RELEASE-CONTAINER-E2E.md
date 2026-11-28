# 官方 Paseo 容器 + QuotaPilot 端到端验证

- 日期：2026-11-28
- Paseo 镜像：`ghcr.io/getpaseo/paseo:latest` + Pi CLI 1.7.0 子镜像
- 运行用户：容器内 `paseo`（uid/gid 1000）
- 工作区：`/workspace`
- Agent home：`/home/paseo`
- Provider：`pi`
- Model：`magpie/raccoon/sn-deepseek-v4-1-flash-1017`
- Run ID：`run-2611282118-8a94`
- Agent ID：`1c7e9582-e7c5-45ac-b862-4461de72e9db`
- Task ID：`exec-2118-8a94-impl`
- 已验证 SHA：`976d5830dc067071537e3e5813f4de7fc1957ea9`
- 合并 SHA：`7dfe736980c95fe627afa04f04e5a48a82fb613f`

## 链路

1. 使用官方 `ghcr.io/getpaseo/paseo:latest` 子镜像安装 `@earendil-works/pi-coding-agent@1.7.0`
2. 容器按官方要求以非 root `paseo` 用户运行，状态目录 `/home/paseo`，工作区 `/workspace`
3. `pro sandbox --json` → `ok=true`
4. `pro dispatch --run` → 容器内 Pi Agent 实际创建并运行
5. verifier 在 `quotapilot-sandbox:1.0` 中执行 `python3 -m unittest discover -s tests -v` → 通过
6. run 状态 `done`
7. 人工 `pro approve exec-2118-8a94-impl` 按固定 SHA 合并
8. `/workspace/hello.py` 已写入，合并提交 `7dfe7369`

## 结论

之前 `create_agent` 崩溃的根因是**自建 Node 镜像不符合 Paseo 官方 Docker 运行模型**。  
按官方镜像/用户/目录结构后，容器化 Agent、QuotaPilot 派发、沙箱 verifier 和人工审批合并在真实 Linux 环境中全链路通过。
