# Google AI Pro / Ultra 订阅调研

调研日期：2026-11-27  
优先级：Google 官方套餐页、帮助中心和 Antigravity 文档。

## 核心结论

Pro 不是“缩水版 Ultra”，而是同一套 Google AI 产品线的较低额度档。付费 Pro 已经包含 Antigravity 5h + 周限额、Gemini 4 前沿模型和 Claude 5.5；Ultra 主要提升额度、优先级、存储、Cloud 赠金、Flow/Colab 额度和独占权益。

## 官方对照

| 项目 | Google AI Pro | Ultra 5x | Ultra 20x |
|---|---:|---:|---:|
| 美国月费 | $19.99 | $99.99 | $199.99 |
| Gemini 使用档位 | 4x 非 AI 套餐 | 5x Pro | 20x Pro |
| Antigravity | 5h 刷新，直到周限额；较高周限额 | 最高 5h 与周限额 | 最高 5h 与周限额 |
| Flow 月度积分 | 1,000 | 10,000 | 25,000 |
| Flow 每日积分 | 50 | 50 | 50 |
| Colab Compute Units | 200 | 1,000 | 2,000 |
| Google Cloud 月度赠金 | $10 | $40 | $100 |
| 存储 | 5 TB（部分 Pro 会员方案为 10 TB） | 20 TB | 30 TB |
| Project Genie | 无 | 有 | 有 |
| YouTube | Premium Lite 个人版 | Premium Family | Premium Family |
| Flow 4K 视频放大 | 无 | 有 | 有 |

## Antigravity 细节

官方 Plans 文档明确：

- 付费 Pro：5 小时额度刷新，直到达到周限额；有较高周限额。
- Ultra：最高 5 小时额度和最高周限额。
- 两者都可购买 AI credits 作为超额补充。

付费 Pro 可用模型包括：

- Gemini 4 Neon / Carbon / Argon / Hydrogen
- Orchestrator
- Claude Sonnet 5.5 / Opus 5.5
- GPT-OSS-120b（2026-11-30 前）

Ultra 的主要优势不是“独占 Claude 5.5”，而是更高配额、优先级和新模型更早访问。

## Flow 细节

- 所有用户每天 50 credits，首次生成触发刷新，未用完不结转。
- Pro 额外 1,000/月，Ultra 5x 额外 10,000/月，Ultra 20x 额外 25,000/月。
- 月度积分按账单周期刷新，不结转。
- 因此 Flow 实时余额可能同时包含月度积分和每日积分；自动校准值应标注为“推断基线”。

## 对本项目的影响

1. Pro Profile 应使用官方 `1,000 Flow / 200 CU / $10 Cloud`，不应继续使用 Ultra 的 `25,000 / 2,000 / $100`。
2. Antigravity 遥测和双窗口逻辑对 Pro 仍然有效，不需要删除 Claude 5h 池。
3. Pro 不应显示 Project Genie。
4. `Gemini 3.8 Flash` 将于 2026-11-30 移除，默认轻量模型改为 `Gemini 4 Hydrogen`。
5. Ultra 应区分 5x 和 20x，不能继续用一个 `$249.99` 月费概括。
6. 自动校准保留为回退机制，但官方套餐值应作为默认基线。

## 来源

- https://one.google.com/intl/en_us/about/google-ai-plans/
- https://support.google.com/googleone/answer/14534406?hl=en
- https://support.google.com/googleone/answer/16286513?hl=en
- https://antigravity.google/docs/plans/
- https://antigravity.google/docs/models/
- https://support.google.com/flow/answer/16526234?hl=en
