# QuotaPilot

[English](README.md) · 简体中文

**给 Google AI Pro / Ultra 用户的本地额度看板和任务规划工具。** 准备开工时，可以先看各项额度还剩多少、何时重置，再按任务需要和预算选择 Agent。看额度、做计划都可以独立使用。需要实际派发任务时，再接入 Paseo。

![QuotaPilot 驾驶舱展示各项剩余额度和任务路由建议](docs/assets/cockpit-demo-zh.gif)

*录屏来自早期版本，当前界面细节可能有所不同。*

## 第一次打开驾驶舱

在 macOS 或 Linux 上准备好 Git 和 Python 3.11 或更高版本，然后在终端运行：

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
pro init
pro daemon
```

打开 **[本机驾驶舱](http://127.0.0.1:7788/)**，用户名是 `quotapilot`。密码由服务首次启动时生成。按上述方式安装后，在项目目录另开一个终端，运行下面的命令即可查看：

```bash
cat "${FLEET_STATE_DIR:-state}/cockpit.password"
```

保留第一个终端即可持续使用驾驶舱，按 Ctrl+C 可停止服务。首次打开时，能看到哪些额度取决于本机已连接的工具和账号。运行 `pro doctor` 可以查看已识别的工具。

## 用一个任务试试规划

假设你要给报表增加 CSV 导出，并补上空报表的测试。在第二个终端激活同一环境，给这项工作设定 2 美元预算：

```bash
source .venv/bin/activate
pro plan "给报表增加 CSV 导出，并为空报表补测试" --budget 2
pro dispatch
```

先看计划里的任务拆分、推荐 Agent 和预估成本。`pro plan` 会保存计划，接着运行的 `pro dispatch` 默认只预览派发过程。如果还没接入额度数据，可以给 `pro plan` 加上 `--offline`，先体验规划。

要开始实际执行，先用 `pro dispatch --status` 查看还缺哪些条件。接入 Paseo、启用执行配置后，才可通过 `--run` 派发任务。改动由你审阅并决定是否合并到 `main`。

## 常见用法

| 我想知道 | 可以怎么做 |
| --- | --- |
| 下一个任务用哪项额度？ | 打开驾驶舱或运行 `pro status`，一起看余额、重置时间和路由建议。 |
| 如何按自己的订阅估算成本？ | 根据套餐填写月费和积分基线。详见[套餐配置说明](docs/PRO-PROFILE.md)。 |
| 如何分享驾驶舱截图？ | 在地址末尾加上 `?privacy=1` 可遮盖邮箱与家目录。分享前再检查画面中的任务名和项目名。 |
| 能接自己的模型做调研吗？ | 安装可选的 `research` 扩展后，可通过 `gpt-researcher` 使用自己的模型服务或本地模型。 |

## 文档与贡献

[完整安装指南](docs/SETUP-FROM-SCRATCH.md) · [配置项说明](.env.example) · [架构设计](docs/ARCHITECTURE.md) · [开发路线图](docs/ROADMAP.md) · [安全问题反馈](SECURITY.md)

欢迎提交 Issue 和 PR。开发流程见[贡献指南](CONTRIBUTING.md)。

QuotaPilot 衍生自 [Google AI Ultra Maximizer](https://github.com/IMYin/google-ultra-maximizer)，采用 [MIT 许可证](LICENSE)。原项目与相关工具的致谢见[贡献者与项目来源](CREDITS.md)。
