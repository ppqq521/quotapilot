# Plan Profile 与官方套餐基线

## 1. 套餐模式

```dotenv
FLEET_PLAN=pro
```

支持：

| Profile | 美国月费 | Flow / 月 | Colab CU / 月 | Cloud / 月 | 存储 |
|---|---:|---:|---:|---:|---:|
| `pro` | $19.99 | 1,000 | 200 | $10 | 5 TB |
| `ultra5` | $99.99 | 10,000 | 1,000 | $40 | 20 TB |
| `ultra20` | $199.99 | 25,000 | 2,000 | $100 | 30 TB |

`FLEET_PLAN=ultra` 为兼容别名，等价于 `ultra20`。

## 2. 额度基线

默认使用官方套餐值：

```dotenv
FLOW_MONTHLY_CREDITS=1000
COLAB_MONTHLY_CU=200
PAID_API_MONTHLY_USD=10
```

- 正数：手动覆盖官方基线。
- `0`：自动记录本月探测到的最高余额，作为推断基线，并标注“自动校准”。
- `FLEET_AUTO_CALIBRATE=0`：关闭自动推断。

## 3. ROI 月费

```dotenv
FLEET_SUBSCRIPTION_MONTHLY_USD=19.99
```

按地区实际价格覆盖；填 `0` 关闭 ROI 计算。

## 4. 模型覆盖

```dotenv
FLEET_CODING_MODEL=antigravity/gemini-4-neon
FLEET_ROUTING_TRIAGE_MODEL=antigravity/gemini-4-hydrogen
```

留空则使用实时额度路由。付费 Pro 已包含 Gemini 4 Neon/Carbon/Argon/Hydrogen、Orchestrator、Claude Sonnet/Opus 5.5；Ultra 主要提升额度与优先级。

## 5. Pro 与 Ultra 的关键差异

- Pro：Flow 1,000/月、Colab 200 CU/月、Cloud $10/月、5 TB。
- Ultra 5x：Flow 10,000/月、Colab 1,000 CU/月、Cloud $40/月、20 TB。
- Ultra 20x：Flow 25,000/月、Colab 2,000 CU/月、Cloud $100/月、30 TB。
- Antigravity：两者都有 5h + 周限额；Pro 额度较低，Ultra 更高。
- Project Genie：仅 Ultra。
- YouTube：Pro 为 Premium Lite 个人版；Ultra 为 Premium Family。
- 4K Flow 视频放大：仅 Ultra。

## 6. 从 Ultra 版迁移

配置按以下顺序检测：

1. `FLEET_SECRETS_PATH`
2. `~/.config/pro-maximizer/secrets.env`
3. `~/.config/ultra-maximizer/secrets.env`
4. `~/.config/fleet-hub/secrets.env`

建议复制旧配置到 Pro 路径，并设置：

```dotenv
FLEET_PLAN=pro
FLEET_SUBSCRIPTION_MONTHLY_USD=19.99
FLOW_MONTHLY_CREDITS=1000
COLAB_MONTHLY_CU=200
PAID_API_MONTHLY_USD=10
```

## 官方来源

- [Google AI plans](https://one.google.com/intl/en_us/about/google-ai-plans/)
- [Google AI Pro benefits](https://support.google.com/googleone/answer/14534406?hl=en)
- [Google AI Ultra benefits](https://support.google.com/googleone/answer/16286513?hl=en)
- [Antigravity Plans](https://antigravity.google/docs/plans/)
- [Antigravity Models](https://antigravity.google/docs/models/)
- [Google Flow credits](https://support.google.com/flow/answer/16526234?hl=en)

调研时间：2026-11-27。额度与价格可能随地区、账号、试用状态和时间变化，以 Google 账户实际显示为准。
