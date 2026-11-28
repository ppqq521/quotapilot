# QuotaPilot 回滚演练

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

## 3. 未执行项

本次未执行 wheel 版本降级重装；需在 GA 发布前用真实 PyPI/local artifact 再演练 `2.4.0 → 2.3.0 → 2.4.0`。
