# 按位置查询代码与诊断

需要确认某个调用到底指向哪里、返回什么类型，或本次编辑新引入了哪些类型错误时，使用语言服务。只知道名称时可先在[项目索引](INDEX.md)中找文件和行号。

## 本地安装

在仓库根目录使用 Node 24 与项目的 Python 虚拟环境。已有内置服务的 Windows 包可直接使用。源码环境的依赖由 `lsp/package-lock.json` 锁定。

```powershell
npm ci --prefix lsp --registry=https://registry.npmjs.org --ignore-scripts --no-fund --no-audit
.\.venv\Scripts\python.exe scripts/lsp_check.py
```

该检查无需模型或网关。它在临时目录启动真实 Pyright 和 TypeScript 服务，验证 Python、TypeScript 与 JavaScript 的跨文件定义、引用、悬浮类型、错误诊断、依赖更新、非 BMP 字符位置、工作树隔离和子进程回收。缺服务会使这条验收命令失败。常规单元测试允许跳过未安装的可选服务。

| 语言 | 服务 | 发现方式 |
|---|---|---|
| Python | Pyright 1.1.414 | `lsp/node_modules/pyright` |
| TypeScript、JavaScript | typescript-language-server 6.1.0、TypeScript 5.9.3 | `lsp/node_modules` |
| Go | gopls，可选 | 启动 AgentFlow 前设置 `MIAO_GOPLS` 为受信任的可执行文件绝对路径 |
| Rust | rust-analyzer，可选 | 设置 `MIAO_RUST_ANALYZER` 为实际服务程序的绝对路径 |

Node 优先使用 `lsp/node.exe`，其次从 PATH 的绝对路径中选择。Go 和 Rust 需要另备语言服务与工具链，未配置时仍可使用静态索引。已在 Windows 上实测 gopls v0.25.0 与 rust-analyzer 1.100.1。发布包不附带这两条工具链。

### 可选 Go 与 Rust 验收

在启动服务的同一终端中设置以下环境变量。示例路径需换成受信任的实际路径。gopls 与 go 放在同一目录，rust-analyzer 与 rustc 放在同一工具链目录。不要指向取决于用户 HOME 的 rustup 代理程序。

```powershell
$env:MIAO_GOPLS = 'D:\Dev\go\bin\gopls.exe'
$env:MIAO_RUST_ANALYZER = 'D:\Dev\rust\bin\rust-analyzer.exe'
.\.venv\Scripts\python.exe scripts/lsp_check.py --native
```

`--native` 要求五种语言均可实测。Go 和 Rust 用例分别跨包、跨模块追踪函数，并在另一个文件更新返回类型，验证原始错误消失。gopls 使用保留根 `go.mod` 模块名的最小清单，不复制 `replace`、工作区覆盖或第三方依赖，关闭模块网络下载、工具链自动切换与 cgo。Rust 从各处的 `lib.rs` 和 `main.rs` 合成无依赖的 `rust-project.json`，缺少入口时按单文件处理。等待 rust-analyzer 模块图就绪后再请求，关闭构建脚本、过程宏和保存时检查。跨 crate 依赖、Cargo 特性和依赖构建生成的类型仍需项目实际构建验证。

`python scripts/native_lsp_check.py` 使用本机 Strata Qwen4 实际发出 `lsp_inspect`，验证 Go 和 Rust 跨文件定义、返回类型、真实工具回执及只读约束。

## 多包仓库与类型声明

所有设置都从查询所属工作树的根目录读取，并经过索引的忽略和文件类型筛选。只向镜像写入重新生成的配置。支持下列字段。

- Python 自动发现包含已收录源码的 `src` 目录，包括 `packages/pay/src`。根目录 `pyrightconfig.json` 或 `pyproject.toml` 的 `[tool.pyright]` 可声明 `extraPaths`、`stubPath` 及 `executionEnvironments` 各项的 `root` 和 `extraPaths`。只使用已收录的目录。外部接口可以在 `stubs/vendor.pyi` 中声明，调用点会显示具体类型。只有声明、没有实现的包可能收到缺少模块源码的提示。
- TypeScript 与 JavaScript 支持根目录 `tsconfig.json` 或 `jsconfig.json` 的 `compilerOptions.baseUrl`、`paths`，可继承同级 `./tsconfig.base.json` 的这两个字段。请使用标准 JSON。工作区内的 `.d.ts` 文件可提供外部模块声明，如 `declare module "vendor" { export function amount(): number; }`。
- 路径使用相对目录和正斜线。绝对路径、上级目录、环境变量展开、外部配置、用户插件和虚拟环境设置不会传给分析器。依赖目录保持排除，接口声明请放在普通源码目录中。修改上述映射后再次查询即可重新加载配置。

例如 `pyproject.toml` 中的两个参数让 `apps/ui/app.py` 可以使用两个包。

```toml
[tool.pyright]
extraPaths = ["packages/core/lib"]
stubPath = "stubs"
```

`tsconfig.json` 的以下设置会把 `@core/calc` 定位到 `packages/core/calc.ts`。

```json
{"compilerOptions":{"baseUrl":".","paths":{"@core/*":["packages/core/*"]}}}
```

## 查询方式

- TUI 按 Ctrl+P 搜索 LSP，输入 `test_quota.py:6:32`。Tab 进入结果面板滚动。正在查看保留副本的隔离运行时，查询该副本。
- HTTP 使用带 owner 令牌的 `GET /v1/project/lsp?path=test_quota.py&line=6&column=32`，指定 `run_id` 可切到对应副本。编码任务可使用 `lsp_inspect` 工具。
- `path` 必须是当前工作树索引内的相对路径。行列从 1 开始，列按 Unicode 码点计数，Tab 占一列，emoji 可能占两个 UTF-16 码元。客户端负责与 LSP 零基 UTF-16 位置双向转换。范围右端不包含在结果中。

返回的 `path`、`line`、`column` 表示查询位置，`language` 和 `server` 标识语言与服务。`definitions` 和 `references` 各项包含相对路径、起止行列及单行 `snippet`。`hover` 包含类型说明。`diagnostics` 是当前文件的诊断，含位置、`severity`、`message`、`source` 和 `code`。交互查询每组最多返回 48 条，`truncated` 标注省略。

| 状态 | 如何理解 |
|---|---|
| `available=false` | 语言服务缺失、连接失败或超时。`reason` 描述原因，定义与引用降级为静态同名候选，列位置为估计值 |
| `available=true` 且 `diagnostics_ready=false` | 导航可用，尚未取得可靠诊断 |
| `diagnostics_ready=true` 且诊断列表为空 | 该文件在本次分析设置下未报告问题 |

独立审查通过 `await services.diagnostics(index, paths, checked=checked)` 批量取证，实际收到诊断的路径才写入调用者给定的列表。基线与副本分别检查修改文件及直接调用方，无法比对的文件标为 `unverified`。审查只把新增的错误级诊断作为阻断证据。已有问题即便行号移动也无需重复计算。测试、人工检查与类型检查各自提供不同的证据。

## 运行范围

AgentFlow 通过 stdio 的 Content-Length JSON-RPC 与语言服务通信。每个工作树和语言族按需启一个服务，最多缓存四个，按最近使用顺序回收。关闭时发送 shutdown 与 exit，超时后终止进程。每次查询复用同一个 ProjectIndex，批量诊断只扫描一次目录。首次查询把同一语言族的可见源码放入临时镜像，后续仅同步新增、修改和删除的文件。临时镜像在释放服务时删除。已通过文件筛选但语法不完整的 Python 源码仍可用于诊断。

Pyright 使用基础类型检查。TypeScript 服务共享 TS 与 JS 的镜像，使用内置配置启用 strict、allowJs、checkJs 并关闭自动类型下载。服务的推送可能只含第一批语法诊断，也可能省略连续的空结果，因此固定调用其两个只读请求 `syntacticDiagnosticsSync` 与 `semanticDiagnosticsSync`。客户端不接受外部命令参数、拒绝服务端申请的工作区编辑，仅返回当前快照内的跳转目标。

语言服务使用独立临时 HOME 和缓存，子进程只接收必要环境变量，不传递 owner 令牌、代理密钥或用户运行时选项。镜像不复制项目插件、原始配置、外部依赖和构建清单。虚拟环境、复杂跨包导入、宏及条件构建可能产生漏报或误报。镜像用于收窄分析范围，服务进程仍有启动账户的系统权限。只应使用可信的本地程序，显式忽略含敏感信息的源码。
