# Python 测试数据

**禁止使用浏览器测试这个项目。** 不运行 `tests/browser/` 或任何会打开浏览器、无头浏览器的测试。界面验收仅使用 Mac 原生应用窗口。

在项目根目录用安装好依赖的 Python 运行 `python -B -m unittest discover -s tests`。`-B` 可避免产生新的 Python 字节码缓存。

需要写数据库、原始响应或备份的测试可以使用 `tools.testing.temporary_workspace(self)`。每次调用都会在系统临时目录创建独立文件夹，返回已存在的绝对路径。测试成功、断言失败或 `setUp` 抛出异常时，`unittest` 都会回收本次临时目录。已使用 `with TemporaryDirectory()` 的测试也会在退出上下文时自行回收。

```python
folder = temporary_workspace(self)
archive = folder / 'archive.sqlite3'
```

先申请目录，再用 `self.addCleanup` 登记连接关闭或服务停止操作，确保它们先于目录回收执行。不要在临时目录中放入真实数据。测试工具不会扫描或清理已有的 `tests/test-data/`、`.build/`、用户数据库或历史快照。强制终止进程可能留下临时文件。

需要复现问题时，可单独保留使用此工具的测试产生的文件。例如在 macOS 或 Linux 中执行以下命令，终端会打印用例名和保留路径。

```sh
LIANBAN_KEEP_TEST_DATA=1 python -B -m unittest discover -s tests -p test_query_cache.py
```

仅值为 `1` 时启用保留。建议仅针对要排查的用例临时设置，保留的文件不会被下一轮测试移除。
