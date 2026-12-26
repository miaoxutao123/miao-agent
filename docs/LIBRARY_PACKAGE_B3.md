# 独立会话整理器 · Windows x64 离线包

将 ZIP 完整解压到可写目录，双击 `MiaoLibrary\MiaoLibrary.cmd`。启动器会切换到解压后的 `MiaoLibrary` 根目录，在这里运行 `library\app.py`。随包提供独立 Python 和 Tk 图形运行时，用户无需安装 Python、启动模型或配置网关。请保留整个目录结构。

## 离线构建

构建机需要 Windows x64 CPython 3.14.6，安装时包含 Tcl/Tk 8.6.15。缓存目录应已有官方 `python-3.14.6-embed-amd64.zip`。在项目根目录运行下列命令，按实际位置指定缓存和新的输出文件名。

```powershell
python -B scripts/library_package_b3.py --runtime-cache .runtime/cache --output dist/MiaoLibrary-win-x64.zip
```

[打包脚本](../scripts/library_package_b3.py)会校验嵌入版 ZIP 的 SHA-256，以及同版本 Tk 依赖清单的 SHA-256。清单不同会停止。脚本只收录 `library` 下的 `app.py`、`archive.py`、`conversations.py`、`README.md`，加上固定运行时文件、启动器和环境检查脚本。它不会下载依赖或复制虚拟环境、第三方包目录、导入数据和数据库。输出采用独占创建，结束时打印 SHA-256 和字节数。

包内的 Python 许可文件在 `runtime\LICENSE.txt`，Tcl/Tk 随附的许可文本在 `runtime\tcl\tk8.6\license.terms`。启动器使用隔离模式，Python 搜索路径限定为包内标准库、动态库、Tkinter 和应用目录。

## 验证解压后的文件

在新目录解压后依次执行以下命令。每条命令都应返回退出码 0。

```powershell
Expand-Archive -LiteralPath dist/MiaoLibrary-win-x64.zip -DestinationPath .runtime/library-check
& .\.runtime\library-check\MiaoLibrary\MiaoLibrary.cmd --check
& .\.runtime\library-check\MiaoLibrary\MiaoLibrary.cmd --self-test
```

`--check` 检查应用脚本语法、Python 搜索路径和工作目录，创建临时 Tk 窗口、ttk 树控件及内存 SQLite 数据库，核实两套 Tcl/Tk 脚本都来自包内。它不会导入应用。第二条启动器命令转交给应用自己的 `--self-test`，用于独立验证应用流程。图形检查需要有可用桌面的 Windows 会话。
