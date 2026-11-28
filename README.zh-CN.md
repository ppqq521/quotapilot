<div align="center">
  <img src="https://cdn.jsdelivr.net/gh/ppqq521/quotapilot@main/docs/assets/hero-quotapilot.png" alt="QuotaPilot" width="100%">
  <h3>面向 Google AI Pro / Ultra 的多 Agent 编排 · 配额/成本感知路由 · 实时额度驾驶舱</h3>
  <p>
    <a href="https://github.com/ppqq521/quotapilot/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ppqq521/quotapilot/actions/workflows/ci.yml/badge.svg"></a>
    <a href="https://github.com/ppqq521/quotapilot/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/ppqq521/quotapilot?style=flat-square"></a>
    <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
    <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/ppqq521/quotapilot?style=flat-square"></a>
  </p>
  <p><b>简体中文</b> · <a href="README.md">English</a></p>
</div>

> **一句话**：把 7 个互不相通的额度池变成一块实时仪表盘，按「能力 × 真实成本」把任务编排成计划 —— **默认 dry-run，合并权永远留给人**。

---

## 🎬 演示

<img src="https://cdn.jsdelivr.net/gh/ppqq521/quotapilot@main/docs/assets/cockpit-demo-zh.gif" alt="QuotaPilot 驾驶舱演示" width="860">

> 界面录屏来自早期版本；当前产品显示名已改为 **QuotaPilot**，技术标识（如 `fleet_hub` / `FLEET_*`）保持不变。

## 😩 为什么需要它

- **池子根本不互通**：Antigravity 周池、Claude 5h 滚动池、Flow 积分、Colab CU、Drive、AI Studio、GCP 赠金——重置节奏和计量单位全不一样。
- **凭直觉一定吃亏**：常在 A 池 100% 空闲时误烧 B 池，或把任务丢给「能力强但贵」的模型却毫无感知。
- **算力是有价的**：缓存命中、上下文悬崖、非高峰折扣，能让同一个任务的真实成本差好几倍。

## ✨ 核心特性

- **7 池实时遥测** —— 直读本机 Language Server，余额 / 重置倒计时 / 近 7 天 API 等价成本一屏看全。
- **零 token 路由判决** —— 纯计算告诉你「现在该用哪个池 / 哪个模型」，不花一分算力。
- **建议式编排（Phase A）** —— `pro plan` 把目标拆成 DAG + 分工 + 成本预估，恒定 `executed=false`，只出计划。
- **半自动执行（Phase B）** —— `pro dispatch` 派发给 Paseo，**默认 dry-run**，独立校验 + 黄区审批 + kill switch。
- **深度调研** —— 基于 `gpt-researcher` + 自有 provider / 本地模型，不碰 Google Gemini/Antigravity/Flow 算力池。
- **隐私遮罩** —— `?privacy=1` 一键脱敏邮箱与家目录，放心截图演示。

## ⚡ 30 秒上手

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot && python3 -m pip install .
pro daemon      # 打开 http://127.0.0.1:7788
```

> 需要 **Python ≥ 3.11**；macOS/Linux 可装后台服务（`pro service install`），Windows 前台运行 `python bin/fleet daemon`。首次：`cp .env.example ~/.config/pro-maximizer/secrets.env && chmod 600 ~/.config/pro-maximizer/secrets.env`。

驾驶舱使用 HTTP Basic 登录。用户名为 `quotapilot`，密码保存在 `fleet.sqlite` 同目录的 `cockpit.password`（状态目录可用 `FLEET_STATE_DIR` 指定）。使用 Prometheus 时，将密码文件只读挂载到 `deploy/prometheus.yml` 配置的路径。

## 🧭 它怎么工作

```
目标 → intake → DAG(taskgraph) → agent_registry(能力×额度×真实成本)
     → router 打分 → Paseo 并行执行 → verifier 独立校验
     → 黄区人工审批合并 → 价值台账
```

两条支柱：**Paseo (:6767)** 负责编码 / Diff / 审批，**QuotaPilot (:7788)** 负责跨池遥测与治理；OpenMausBot (:8799) 为可选扩展。细节见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 与 [`AGENTS.md`](AGENTS.md)。

## ⚙️ 配置 & 命令

<details>
<summary><b>常用配置</b>（完整见 <a href=".env.example">.env.example</a> / <a href="docs/PRO-PROFILE.md">docs/PRO-PROFILE.md</a>）</summary>

| 键 | 默认 | 说明 |
|---|---|---|
| `FLEET_PLAN` | `pro` | `pro` / `ultra5` / `ultra20` |
| `FLEET_SUBSCRIPTION_MONTHLY_USD` | `19.99` | 用于 ROI 的实际月费 |
| `FLOW_MONTHLY_CREDITS` / `COLAB_MONTHLY_CU` | `1000` / `200` | 月度基线，设 `0` 为自动校准 |
| `PAID_API_MONTHLY_USD` | `10` | Paid API / GCP 赠金基线 |
| `FLEET_PORT` | `7788` | 驾驶舱端口（仅 loopback） |
| `PASEO_URL` | `http://127.0.0.1:6767` | Paseo 地址 |
| `FLEET_PRIVACY_MODE` | `0` | `1` 时脱敏邮箱与路径 |

</details>

<details>
<summary><b>CLI 速查</b>（`pro`，别名 `fleet` / `ultra`）</summary>

| 命令 | 用途 |
|---|---|
| `pro status [--json]` | 7 池 / Burn Advisor / 轮子 / 任务 |
| `pro plan "<目标>"` | 建议式编排（只出计划，不执行） |
| `pro dispatch [--run]` | 派发到 Paseo（默认 dry-run；支持 `--kill`） |
| `pro research "<主题>"` | 深度调研（自有 provider / 本地模型） |
| `pro refresh-telemetry` / `pro sync-gcp-credits` | 刷新探针 / 无头读 GCP 赠金 |
| `pro paseo-pair` / `pro daemon` / `pro service` | 配对 Paseo / 起服务 / 后台服务管理 |

</details>

## 🔒 安全与隐私

- **仅 loopback**：驾驶舱绑定 `127.0.0.1`，绝不直接暴露公网；远端访问走 Paseo Relay（E2E/TLS/配对）。
- **CSRF + Origin**：所有改状态的 `POST` 强制 CSRF token 与同源校验。
- **密钥外置**：凭证只在 `~/.config/pro-maximizer/secrets.env`（`0600`），不入库、不回显 HTML。
- **默认保守**：自动化默认关闭 / sandbox / dry-run；**合并 `main` 永远人工**；kill switch 一键熔断。

## 🗺️ Roadmap

- **Phase A 建议式路由** ✅ 已合并 `main` · `pro plan` / `/api/plan`
- **Phase B 半自动执行** ✅ 已合并 `main` · `pro dispatch` + verifier + 黄区审批
- **Phase C 全自动 + 学习 + 多机** ✅ 已合并 `main` · `pro value` / `pro schedule`
- **Phase D 生产化 MVP** ✅ 已合并 `main` · 沙箱策略 / `/metrics` / 事件通知 / 学习闭环 / 多机发现
- **QuotaPilot v1.0 GA** 🚧 进行中 · 范围与准入见 [`docs/RELEASE-PLAN.md`](docs/RELEASE-PLAN.md)

详见 [`docs/ROADMAP.md`](docs/ROADMAP.md) 与 [`docs/RELEASE-PLAN.md`](docs/RELEASE-PLAN.md)。

## 🤝 贡献 & 许可

欢迎 Issue / PR；提交前请跑 `python3 -m unittest discover -s tests -v`（v1.0 候选前为 **154 项**，候选 SHA 与实测结果记入发布日志）。规则见 [`CONTRIBUTING.md`](CONTRIBUTING.md) 与 [`AGENTS.md`](AGENTS.md)。

本项目受 **Google AI Ultra Maximizer**（<https://github.com/IMYin/google-ultra-maximizer>，MIT）启发并衍生，原始版权按 MIT 保留在 [`LICENSE`](LICENSE)，致谢见 [`CREDITS.md`](CREDITS.md)。**MIT License** © QuotaPilot Contributors。

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=ppqq521/quotapilot&type=Date)](https://star-history.com/#ppqq521/quotapilot&Date)
