# QuotaPilot

**QuotaPilot** —— 面向 Google AI Pro / Ultra 订阅的计划感知控制面与实时额度驾驶舱。

保留原项目的本地额度探针、SQLite 状态、Burn Advisor、Paseo / OpenMausBot 集成、Git Worktree 审批流和本地驾驶舱；把 Ultra 专属的套餐假设改成可配置的 **Pro Profile**。

## Pro 版核心变化

- 默认 `FLEET_PLAN=pro`，界面显示 QuotaPilot。
- 内置官方套餐基线：Pro `1,000 Flow / 200 CU / $10 Cloud / 5 TB`，Ultra 5x `10,000 / 1,000 / $40 / 20 TB`，Ultra 20x `25,000 / 2,000 / $100 / 30 TB`。
- 仍支持自动校准：把 Flow / Colab 基线设为 `0` 时，记录本月最高实时余额并标注“自动校准”。
- ROI 使用你配置的实际月费，不再硬编码 Ultra 的 `$249.99`。
- 支持覆盖主力编码模型和轻量任务模型。
- Pro 模式只显示 `$10` 赠金预设，不显示 Ultra 专属预设。
- 配置目录优先使用 `~/.config/pro-maximizer/`，同时兼容原 Ultra / QuotaPilot 配置。
- 修复 wheel 打包后 `ultra` 入口无法找到 `bin/fleet` 的问题。
- 新增 `pro` 命令，同时保留 `ultra`、`fleet` 别名。
- 通知 URL 不再回显到 HTML。

## 安装

```bash
git clone <your-pro-repo-url> google-pro-maximizer
cd google-pro-maximizer
./scripts/bootstrap.sh --minimal --start-service
```

或者：

```bash
python3 -m pip install .
pro daemon
```

Windows 可前台运行 `python bin/fleet daemon` 或 `python -m fleet_hub.cli daemon`；`launchd` / `systemd` 后台服务安装仍仅支持 macOS / Linux。

打开：<http://127.0.0.1:7788>

## 配置

```bash
cp .env.example ~/.config/pro-maximizer/secrets.env
chmod 600 ~/.config/pro-maximizer/secrets.env
```

推荐配置：

```dotenv
FLEET_PLAN=pro
# 官方 Pro 基线；可按地区实际价格覆盖
FLEET_SUBSCRIPTION_MONTHLY_USD=19.99

# 官方 Pro 月度额度；设为 0 可切换为自动校准
FLOW_MONTHLY_CREDITS=1000
COLAB_MONTHLY_CU=200
PAID_API_MONTHLY_USD=10
FLEET_AUTO_CALIBRATE=1

# 可选：覆盖自动路由结果
# FLEET_CODING_MODEL=antigravity/gemini-4-neon
# FLEET_ROUTING_TRIAGE_MODEL=antigravity/gemini-4-hydrogen
```

也可以在驾驶舱的 `⚙️ Settings` 中修改。

## 官方套餐差异（2026-11）

| 项目 | Google AI Pro | Ultra 5x | Ultra 20x |
|---|---:|---:|---:|
| 月费（美国） | $19.99 | $99.99 | $199.99 |
| Gemini / Antigravity | 4x 基础档；5h + 周限额 | 5x Pro | 20x Pro |
| Flow 月度积分 | 1,000 | 10,000 | 25,000 |
| Colab Compute Units | 200 | 1,000 | 2,000 |
| Google Cloud 月度赠金 | $10 | $40 | $100 |
| Drive / Gmail / Photos 存储 | 5 TB | 20 TB | 30 TB |
| Project Genie | 无 | 有 | 有 |
| YouTube | Premium Lite 个人版 | Premium Family | Premium Family |

付费 Pro 在 Antigravity 中同样可使用 Gemini 4 Neon/Carbon/Argon/Hydrogen、Orchestrator、Claude Sonnet/Opus 5.5；区别主要是额度、优先级和 Ultra 专属权益。

来源：[Google AI 官方套餐对照](https://one.google.com/intl/en_us/about/google-ai-plans/)、[Antigravity Plans](https://antigravity.google/docs/plans/)、[Antigravity Models](https://antigravity.google/docs/models/)、[Flow Credits](https://support.google.com/flow/answer/16526234?hl=en)。

## 重要边界

- Antigravity 额度来自本机 Language Server 实际返回；Pro 账号没有的模型或窗口不会凭空创造。
- Flow / Colab 默认使用官方套餐基线；设为 `0` 时才使用自动校准。
- Project Genie 为 Ultra 专属，Pro 卡片只显示 Google Flow。
- Flow、Colab、GCP 仍依赖各自的 CLI / 登录会话。
- AI Studio 卡片目前只是太平洋午夜重置时钟，不是真实每日用量。
- GCP 赠金是手动同步的账单快照，不是持续实时余额。
- 本地 HTTP 服务只应绑定 `127.0.0.1`，不要直接暴露公网。

## 测试

```bash
python3 -m unittest discover -s tests -v
bash -n scripts/bootstrap.sh
```

## 致谢 / Acknowledgements

QuotaPilot 受开源项目 **Google AI Ultra Maximizer**（<https://github.com/IMYin/google-ultra-maximizer>，MIT 协议，原作者及贡献者）的架构与思路启发并衍生，特此致谢。原始版权声明按 MIT 要求保留在 [LICENSE](LICENSE) 中。

MIT License。
