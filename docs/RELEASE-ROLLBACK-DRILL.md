# QuotaPilot 回滚演练

- 日期：2026-11-28

## 1. 配置回滚：恢复 dry-run 默认

设置：

```text
FLEET_EXECUTOR_DRY_RUN=1
```

执行 `pro dispatch --run` 后：

```json
ok=false
executed=false
real_run_blockers=["FLEET_EXECUTOR_DRY_RUN=1（默认干跑；真跑需显式设为 0）"]
```

结论：把执行器恢复到默认干跑后，真跑被阻断。

## 2. 数据回滚：SQLite 一致性备份

使用 SQLite 在线备份而非直接复制主文件：

```bash
sqlite3 <db> ".backup '<backup>'"
```

演练结果：

- 原始值：`before`
- 修改后：`after`
- 从 backup 恢复后：`before`

结论：SQLite 备份恢复路径可用。

## 3. 版本降级/恢复演练（已完成）

已用本地 artifact 完成 wheel 版本降级重装：

```text
从提交 14f5bbb 构建 quotapilot-2.3.0 wheel
安装 2.3.0 → importlib.metadata.version = 2.3.0
强制重装 2.4.0 → importlib.metadata.version = 2.4.0
```

结论：版本降级与恢复路径可用。
