# 命令行异常在恢复 stderr 之前打码

**日期** 2026-12-20

**状态** implemented / bug-fix

PR #1 的 `87173ed` 和 `a0b3489` 给各子命令的标准输出和错误输出加了打码层。此前没有单独记录这份约定。
`scan`、`diagnose`、`apply` 等子命令抛出异常时，`main` 退出 `runlog.redacting` 后，解释器才把 traceback
写到原来的 stderr。请求 URL 和上游异常中的凭据因此可能直接进入日志。

## 输出约定

- 配置加载成功后，`main` 用 `runlog.redacting` 包住子命令。`run` 的时间戳在这一层之内添加。
  `Redacting` 把同一行的多次写入拼好，再交给 `notify.redact`。`flush()` 只刷新下层流，
  半行留到换行或 `finish()`，即使密钥分两次写入也能匹配。
- `notify.redact` 遮盖 URL 和请求头里的常见凭据，并按原文替换长度达到 `_LITERAL_MIN` 的配置密钥。
  较短的值出现在普通文本里仍可能漏过，启动时 `warn_short_secrets` 提示变量名和长度，省略实际值。
- `main` 现在在打码层内捕获未处理的 `Exception`，用 `traceback.print_exc()` 保留完整异常链，
  返回 `EXIT_CRASH`（1）。`cmd_run` 仍自行记录健康报告。`KeyboardInterrupt` 和 `SystemExit` 照常传播。

`tests/test_output_redaction.py` 用合成数据覆盖跨 `flush()` 的字面密钥、异常链中的凭据、退出码、
输出流恢复和用户中断。`tests/test_run_lock.py` 还验证 `apply` 出错退出后运行锁可以立即重新获取。
