# JadeView 运行库

将与 Python 位数一致的 JadeView 3.3 运行库放在此目录（ABI `0x00030004`）。

- Windows 使用 `JadeView.dll`
- Linux 使用 `libJadeView.so`

运行库可通过 `--dll` 或环境变量 `JADEVIEW_LIBRARY` 指定。运行库独立分发，示例源码的 MIT 许可证仅适用于本示例。

Windows 主窗口可用 `python run.py --quick-reopen` 启用快速重开。关闭后最多保留已隐藏窗口 5 秒：以相同参数重新启动会直接恢复旧窗口和 WebView；不重开则自动正常退出。默认关闭，不影响示例窗口或其他宿主。
