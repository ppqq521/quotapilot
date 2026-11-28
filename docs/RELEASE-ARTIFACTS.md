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

## 仍待完成

- 在 macOS 与 Linux 干净机器上重复安装 smoke test
- 验证卸载与旧版本升级路径
- 发布前用最终候选提交重新生成并记录 SHA256
