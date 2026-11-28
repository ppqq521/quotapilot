# v1.0 GA 发布工件验证记录

- 日期：2026-11-28
- 分支：`release/quotapilot-v1.0-ga`
- 包版本：`2.4.0`
- 产品发布名：QuotaPilot v1.0 GA

## 构建

```bash
uv build
```

产物：

- `dist/quotapilot-2.4.0-py3-none-any.whl`
- `dist/quotapilot-2.4.0.tar.gz`

## wheel 元数据

- `Name: quotapilot`
- `Version: 2.4.0`
- `License: MIT`
- `Project-URL: Homepage/Repository/Issues -> https://github.com/ppqq521/quotapilot`

## 入口点

```text
pro = fleet_hub.cli_entry:main
fleet = fleet_hub.cli_entry:main
ultra = fleet_hub.cli_entry:main
```

## 干净安装验证

在临时虚拟环境 `uv venv /tmp/qt-ga-venv` 中安装 wheel，并从仓库目录之外导入：

```text
fleet_hub /tmp/qt-ga-venv/lib/python3.13/site-packages/fleet_hub/__init__.py
version 2.4.0
```

`pro --help` 与 `fleet --help` 均可启动。

## CI 工件任务

`.github/workflows/ci.yml` 的 `build` job 会：

1. 构建 sdist + wheel
2. 校验 wheel 名称、版本和三个 console script
3. 上传 `quotapilot-dist` artifact

## 最终候选工件

最终候选提交：`3b0dd35`（交叉审查收口后的提交）

在独立 worktree `/tmp/qp-final-candidate2` 中从该提交重新构建：

- `dist/quotapilot-2.4.0-py3-none-any.whl`
- `dist/quotapilot-2.4.0.tar.gz`

SHA256：

```text
32a687f07f1e3ec7da49d5a80cc57da486fbb1fc2e604c586cd01d03bc0cec14  quotapilot-2.4.0-py3-none-any.whl
ec3e44f04174aa88c417880519a03c7ebc5120197a4055b79359d5f6aea22352  quotapilot-2.4.0.tar.gz
```

工件元数据校验：wheel 内已包含 `dist-info/licenses/LICENSE` 与 `dist-info/licenses/CREDITS.md`。

## 干净机器 smoke

### macOS

在独立 venv `<mac-venv>`（Python 3.13，隔离 `HOME=<mac-isolated-home>`）中：

- 安装 `2.3.0` → `importlib.metadata.version = 2.3.0`
- `pro --help` 可启动
- 升级安装 `2.4.0` → `2.4.0`
- `fleet --help` / `ultra --help` 可启动
- 卸载后 `import fleet_hub` 失败，`pro` 命令消失

### Linux / WSL Ubuntu 24.04

在独立 venv `<linux-venv>`（Python 3.12，隔离 `HOME=<linux-isolated-home>`）中：

- 安装 `2.3.0` → `2.3.0`
- `pro --help` 可启动
- 升级安装 `2.4.0` → `2.4.0`
- `fleet --help` / `ultra --help` 可启动
- 卸载后 `import fleet_hub` 失败，`pro` 命令消失

## 升级/卸载路径

- 旧版本 `2.3.0` → `2.4.0` 覆盖升级通过
- `pip uninstall quotapilot` 后包和 CLI 入口清理通过
- 两个平台均使用隔离 HOME，不污染用户配置

## 收口状态

无剩余待完成项。

