# 本机测试预设

AgentFlow 启动时解析测试工具路径，向 Rust Runner 注册进程参数。每次测试均需单独审批。审批中的 `binding` 保存 `command`、`args` 和 `timeout_ms`，启用定向测试、低完整性或离线缓存时还会包含相应设置。普通后台预设和技能不能覆盖下列名称。

| 名称 | 固定命令 | 时限 |
|---|---|---|
| `python_unittest` | `<python> -I -B -X utf8 -m unittest discover -s . -p test*.py` | 60 秒 |
| `pytest` | `<python> -I -B -X utf8 -m pytest -q -p no:cacheprovider -o pythonpath=.` | 120 秒 |
| `cargo` | `<cargo> test --offline` | 120 秒 |
| `go` | `<go> test -mod=readonly ./...` | 120 秒 |
| `npm` | `<node> <npm-cli.js> --offline test` | 120 秒 |
| `tsc` | `<node> <tsc> --noEmit --pretty false` | 120 秒 |

`python` 取启动 AgentFlow 的解释器，pytest 需要安装在该环境中。Cargo、Go 和 Node 从启动器 PATH 的绝对目录查找，rustup 管理的 Cargo 会解析为工具链路径。npm 使用 Node 及其配套 npm CLI。TypeScript 优先读取 `MIAO_TSC_JS` 指定的可信绝对脚本路径，未指定时依次查找随包的 `lsp/node_modules/typescript/bin/tsc` 和开发目录 `desktop/node_modules/typescript/bin/tsc`。仅在运行 TypeScript 且 PATH 无 Node 时使用 `lsp/node.exe`。工具和依赖变更后请重启服务。`available` 表示发现工具入口，不能保证项目具备编译所需的链接器、库或测试数据。

## 使用接口

1. `GET /v1/test-profiles` 获取包含 `name`、`label`、`available`、`command`、`args` 和 `timeout_ms` 的数组。未知或不可用的名称返回冲突。
2. 手工测试向 `POST /v1/tests` 提交 `{"profile":"pytest"}`。未指定时使用 `python_unittest`。编码或隔离请求使用消息字段 `test_profile`，例如 `{"message_id":"fix-01","mode":"isolated","test_profile":"go","text":"修复求和函数并验证"}`。
3. 通过[审批接口](CONTRACTS.md)核对并批准。拒绝时不会创建进程。批准后 `test_started` 和 `test_result` 关联同一 `job_id`，可从[作业接口](JOBS.md)读取退出码、日志及终态。手工测试不调用模型。
4. Python 测试未发现用例时 AgentFlow 报告 `no_tests`。若 pytest 标准汇总行仅含跳过的用例，亦按 `no_tests` 处理。`test_result.test_counts` 收录汇总行中实际出现的 `passed/failed/skipped/xfailed/xpassed`。存在跳过或预期失败时，复核与手工检查摘要附上分项数。pytest 显式将项目根目录加入导入路径，支持 `tests/` 子目录的用例导入根目录模块。Cargo 和 Go 在空测试集上仍可能返回退出码 0。标准输出未超过 4 KiB 时，AgentFlow 按各测试组和包的汇总结果识别全空测试集。日志截断或工具自定义输出时应查看完整日志确认覆盖。`tsc` 检查类型，不执行单元测试。

## 定向执行

隔离运行在多份测试文件中只找到一份相关 Python 测试时，可先申请执行该文件。定向成功后还会另行申请完整测试。普通手工测试仍使用完整预设。定向审批在 `arguments` 和 `binding` 都包含 `targets`，并展示实际参数。Rust 复核单个文件的类型、相对路径和命令格式。示例操作为 `{"profile":"pytest","targets":["tests/test_invoice.py"]}`。

- `python_unittest` 支持根目录下的 `test*.py` 文件，名称仅使用英文字母、数字和下划线。实际命令将 `discover -p` 的通配符替换为选定文件名。unittest 发现机制仍可能匹配子包中的同名文件。
- `pytest` 支持子目录下的 `test*.py` 或 `*_test.py`，参数末尾追加 `--` 和选定相对路径。
- 未找到合适目标、涉及多个目标或预设不支持时，`targeted` 返回空值，调用方可以选择完整预设。定向测试成功仅说明本次选取的测试成功。

## 文件、缓存与权限

作业工作目录为当前工作区或[隔离副本](ISOLATION.md)的 `work`。普通测试把临时目录、主目录和编译缓存放在 `<state>/build`，隔离测试使用 `<state>/isolations/<run_id>/build`。作业状态与日志保存在同级 `jobs`。测试进程清空继承环境，重新设置专用目录、最小工具路径和平台运行所需变量。服务令牌、模型密钥、宿主的 npm/Cargo 用户配置均不会作为继承环境传给测试。普通后台预设继续使用其原有环境规则。

Cargo 使用专用离线缓存和 `target`。Go 禁用模块代理、校验服务和自动下载工具链。npm 使用独立缓存和离线模式。pytest 关闭第三方插件自动发现和本地缓存。服务不会替项目自动安装依赖。外部依赖缺失时应查看错误日志。

### 受信离线依赖

可在启动前把 `MIAO_OFFLINE_CACHE` 设为工作区和构建目录之外的受信绝对目录。只提供经检查的、已脱敏的依赖快照。该目录允许以下子树。

| 子树 | 用途 |
|---|---|
| `cargo-home/registry/index` 和 `cargo-home/registry/cache` | Cargo 索引及已下载的包 |
| `go/pkg/mod/cache/download` | Go 已下载的模块缓存 |
| `npm-cache/_cacache` | npm 内容缓存 |
| `node_modules` | 已安装的 CommonJS 模块，供 npm 测试通过 `NODE_PATH` 查找 |

每份工作树按配置路径首次使用时复制到独立的 `build/deps-<路径摘要>`。重开同一目录复用自己的缓存，换一个来源路径会建立新副本。请使用带版本的目录更新依赖，同路径修改不会刷新已有副本。该机制不创建共享硬链接，不将副本中的改动写回来源，也不复制来源根目录的 npmrc、Cargo 配置和凭据。缓存中的链接会导致导入失败。`NODE_PATH` 无法解决所有 ESM 和 TypeScript 模块解析问题。建议只提供本项目需要的依赖，避免重复占用磁盘。

### 可选 Windows 低完整性

默认 `MIAO_TEST_IDENTITY=normal`。在 Windows 宿主上设为 `low` 并重启，可限制六种内置测试进程的写入权限。AgentFlow 只给新建的 `build/low` 设置可继承的低完整性标签，测试主目录、临时目录和缓存均放入其中。原工作区、隔离源码及已安装工具的权限保持原样。Rust 在恢复测试进程主线程前调整其令牌，失败时直接终止进程。其他平台或身份值不受支持时会拒绝该配置。详见微软的[强制完整性控制说明](https://learn.microsoft.com/en-us/windows/win32/secauthz/mandatory-integrity-control)和[目录标签命令](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/icacls)。

低完整性进程通常无法改写普通中完整性文件，包括需要在源码目录新建的锁文件、覆盖率数据等。这些测试可能失败。测试仍可读取当前用户可见的内容、访问网络或写入其他允许低完整性写入的目录。离线参数只约束包管理器，测试代码自身产生的写入不计入编辑回执。普通后台命令、语言服务和审批后的 Rust 编辑沿用原有权限。请只运行可信项目。

## 实机回归

在已安装项目依赖且已构建 Runner 的环境中执行 `python scripts/multilang_check.py --require-all`。脚本使用临时合成工程、进程内 ASGI 服务和真实 Rust 进程，核对六个预设、审批参数、拒绝不派发、退出码、定向测试、Node 离线依赖和 TypeScript 类型错误。省略 `--require-all` 时会明确列出并跳过缺少工具的预设。

在 Windows 宿主追加 `--restricted` 可验证低完整性进程能写专用临时目录，且向普通源码目录写文件时会收到访问拒绝。文件系统虚拟化环境可能改变该结果。
