# QuotaPilot

[English](README.md) · **简体中文**

代码还没审完，常用模型的周额度已经见底。换一个模型继续，还是等额度重置？

QuotaPilot 把 Google AI Pro / Ultra 的额度、重置时间和模型建议放进一个本地驾驶舱。给它一个开发任务和预算，你还能在开工前看清楚：谁来写代码，谁来补测试，谁来做最后的审查。通过 Paseo，你可以把本机已配置的 Codex、Claude Code、Pi 和 Antigravity 放进同一份计划。

![驾驶舱中的额度、重置时间和模型建议](docs/assets/cockpit-demo-zh.gif)

*当前驾驶舱演示（示例数据）：查看剩余额度和路由建议，浏览 Paseo 与 OpenMausBot，再切到编排页查看各步骤的 Agent 分工。*

## 用 Paseo 把一项开发任务交给多个 Agent

QuotaPilot 从 **Paseo** 读取当前可用的 Agent 和模型。规划时会考虑任务类型、可用额度和预计成本；你也可以给某一步指定 Agent 和模型。离线示例使用内置目录，实际可派发的选择取决于你的 Paseo 配置。

| 接入方式 | 在任务里做什么 |
| --- | --- |
| Codex、Claude Code | 作为独立的 Agent 候选，可被分配到实现、测试或代码审查步骤。 |
| Antigravity | 使用其提供的模型；路由时可参考驾驶舱里的订阅额度。 |
| Pi + Magpie | 由 Pi 执行任务，通过 Magpie 网关调用模型。适合把选定步骤交给另一条模型调用路径。 |

例如，给报表增加 CSV 导出时，你可以让 Codex 实现导出，让 Claude Code 检查空报表的处理，也可以指定 Pi 通过 Magpie 调用模型。执行前可以逐步查看推荐的模型、任务依赖和预估成本。

1. **预览派发。** 保存计划后，运行 `python3 bin/fleet dispatch` 查看将派发的工作。`dispatch --status` 会列出当前执行条件和最近的运行记录。
2. **执行和审阅。** 配置好 Paseo 和执行权限后，显式使用 `dispatch --run`。Agent 在独立的 Git 工作区里修改代码，你可以在 Paseo 中查看差异、响应工具审批。独立验证器检查交付后，由你决定是否合并对应的提交。
3. **换设备跟进。** 在已配置的主机上运行 `python3 bin/fleet paseo-pair`，获取配对入口，从手机或桌面继续跟进会话。[Paseo 配对指南](docs/SETUP-FROM-SCRATCH.md)

**一次实测：保留 Codex 额度，改用 Pi 完成任务。** 在三个临时测试项目里，QuotaPilot 通过 Paseo 把实现任务交给 Pi，使用 Magpie 提供的 `hy4-flash-free`。Pi 在独立工作区修改文件，验证器运行单元测试，最后由人审批并合并已验证的提交。三次运行均未使用 Codex 额度。[查看端到端验证记录](docs/RELEASE-MAGPIE-E2E.md)

## 用 OpenMausBot 做后台巡检（可选）

当你离开电脑后还想有人留意项目收件箱、整理待处理事项，或者在自己的 Linux VPS 上跑定时检查，可以接入 OpenMausBot。仓库附带一个双机器人团队模板，两个角色共用 `ultra-command` 房间：

| 角色 | 适合交给它的工作 |
| --- | --- |
| **Ultra Chief** | 关注项目收件箱和订阅额度，在需要处理时汇总；收到要求后安排后台调研。读取驾驶舱数据需要本机认证。 |
| **VPS Cloud Scout** | 承担浏览器调研和定时检查。绑定自己的 Linux VPS 后，可以把需要持续运行的任务放到该主机。 |

接入 OpenMausBot 后，运行 `python3 bin/fleet maus status` 检查服务。额度变化时，用 `python3 bin/fleet rebalance --dry-run` 查看哪些空闲机器人会切换模型。预览会列出原模型和目标模型，并跳过忙碌中的机器人。确认后去掉 `--dry-run` 才会应用调整。

如果已有自己的机器人团队，先检查模板再使用 `maus apply-team`：底层命令带有 `--prune`，会清理目标团队中未列入模板的成员。[双机器人团队模板](teams/ultra-solo-studio/team.template.yaml) · [集成架构](docs/ARCHITECTURE.md)

使用自己的模型服务做深度调研，也可以单独启用 [gpt-researcher 后端](fleet_hub/deep_research/)。

## 先试一条命令

有 Git 和 Python 3.11+ 就可以试。下面的例子离线生成计划，跳过实时额度查询：

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot
python3 bin/fleet plan "实现 CSV 导出并编写测试" --offline --budget 2 --no-save --json
```

这次离线运行里，规划器给出了以下分工（节选自 JSON 输出）：

| 步骤 | 推荐模型 |
| --- | --- |
| 拆解规格、风险与验收标准 | Gemini 3.8 Flash |
| 按白名单实现改动 | Claude Sonnet 5.5 |
| 补齐并通过验收测试 | Gemini 3.8 Flash |
| 独立复核差异与回归风险 | Claude Opus 5.5 |

这里的 2 美元是规划预算。返回的 `executed: false` 表示这次只生成了建议。接入实时额度后，同一任务的推荐模型可能会变。

## 打开本机驾驶舱

在刚才的项目目录中运行（macOS / Linux）：

```bash
python3 bin/fleet init
python3 bin/fleet daemon
```

打开 [127.0.0.1:7788](http://127.0.0.1:7788/)，使用 `quotapilot` 登录。首次启动会生成密码。在项目目录另开一个终端查看：

```bash
cat "${FLEET_STATE_DIR:-state}/cockpit.password"
```

保留运行服务的终端，按 Ctrl+C 可停止。想安装 `pro` 快捷命令或配置后台服务，可查看[完整安装指南](docs/SETUP-FROM-SCRATCH.md)。

## 日常用法

| 想做什么 | 在项目目录运行 |
| --- | --- |
| 查看各项额度和模型建议 | `python3 bin/fleet status` |
| 检查本机识别到了哪些工具 | `python3 bin/fleet doctor` |
| 生成并保存一份使用当前额度的计划 | `python3 bin/fleet plan "实现 CSV 导出" --budget 2` |
| 预览上一次保存的计划如何派发给 Paseo | `python3 bin/fleet dispatch` |

实际派发需要配置 Paseo、启用执行并显式传入 `--run`。合并改动前由你审阅。

## 文档与贡献

[完整安装指南](docs/SETUP-FROM-SCRATCH.md) · [配置项说明](.env.example) · [架构设计](docs/ARCHITECTURE.md) · [开发路线图](docs/ROADMAP.md) · [安全问题反馈](SECURITY.md)

欢迎提交 Issue 和 PR。开发流程见[贡献指南](CONTRIBUTING.md)。

QuotaPilot 衍生自 [Google AI Ultra Maximizer](https://github.com/IMYin/google-ultra-maximizer)，采用 [MIT 许可证](LICENSE)。原项目与相关工具的致谢见[贡献者与项目来源](CREDITS.md)。
