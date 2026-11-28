# QuotaPilot

[English](README.md) · **简体中文**

代码还没审完，常用模型的周额度已经见底。换一个模型继续，还是等额度重置？

QuotaPilot 把 Google AI Pro / Ultra 的额度、重置时间和模型建议放进一个本地驾驶舱。给它一个开发任务和预算，你还能在开工前看清楚：谁来写代码，谁来补测试，谁来做最后的审查。

![驾驶舱中的额度、重置时间和模型建议](docs/assets/cockpit-demo-zh.gif)

*先看各项额度还剩多少、何时重置，再看驾驶舱推荐哪个模型。录屏来自早期版本，可见数据取决于本机连接的工具和账号。*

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
