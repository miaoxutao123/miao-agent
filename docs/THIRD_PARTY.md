# 第三方声明与发行核对

发行包的 `third_party/THIRD_PARTY_NOTICES.txt` 按组件列出版本、来源、许可标识及原始声明。先查组件名，再搜索同一行组下的文本编号。相同文本只存一份。`inventory.json` 包含完整的文本摘要和上游包标识，`supplement.json` 记录从上游补充的声明。

项目自有许可里的非商业用途和主体限制仅针对 MiaoAgent 原创内容。第三方组件保留各自的条款、再分发权利和来源说明。MCP 的 Python SDK 采用 MIT 许可，须保留其中的 Anthropic 版权声明。该署名不表示会连接其模型服务。

## 发行内容

- **Windows 桌面**。Rust 清单按 GNU Windows x64 的实际依赖图生成，包含构建依赖。五个 MPL 2.0 依赖的上游源码包随 `third_party/MPL-2.0-SOURCES.zip` 提供。解压后每个 `.crate` 都是原始 tar.gz，摘要可与 Cargo.lock 核对。具体权利见 [Mozilla Public License 2.0](https://www.mozilla.org/en-US/MPL/2.0/)。
- **Windows 系统组件**。独立校验 WebView2Loader.dll 与绑定包内 x64 文件的摘要，并附 [WebView2 SDK 1.0.3650.58 的原始许可](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3650.58/License)。目标电脑需有 [WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) 与 [Visual C++ Redistributable x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)。发行包排除了独立的 `vcruntime140.dll` 和 `vcruntime140_1.dll`。微软的[运行库再分发要求](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)仅适用于其对应组件。
- **模型网关**。按实际 Go 网关二进制中记录的模块版本核对 go.sum，收集相应许可证和第三方声明。数值移植样例继续保留 `ports/native/GO-LICENSE.txt` 与 `NOTICE.txt`。
- **Python 与语言服务**。便携版保留 CPython、各 wheel、Node.js 和语言服务器附带的通知。AsyncSSH 使用 [EPL 2.0](https://www.eclipse.org/legal/epl-2.0/)，源码随 Python 包提供。pathspec、certifi 以及 pywin32 中的 adodbapi 仍分别受上游许可约束。可直接从 `runtime/Lib/site-packages` 读取对应源码或数据。
- **测试样本**。源码树中的原始仓库归档保留包内声明。`corpus19.zip` 是选取的源文件与许可，清单按每个子项目记录。只有随包提供的文件属于实际分发内容。模型权重、第三方浏览器、Office、Blender、KiCad 均需另行取得。

## 复核与重建

在项目根目录运行以下命令。前两条只核对已存在的文件，不访问网络。

```powershell
python -B scripts/notices.py
python -B scripts/notices.py --package dist/miao-agent-1.0.0-source.zip --package dist/miao-agent-1.0.0-windows-x64.zip
```

更新依赖后，先按锁文件完成前端依赖安装并编译 Windows 产物。在配置了本地 Go 和 Rust 工具链的维护环境中，令 `$buildRoot` 指向该次构建的离线缓存，再运行以下命令。

```powershell
python -B scripts/notices.py --generate $buildRoot
python -B scripts/notices.py
```

生成器使用 Python 3.14、Cargo、Go、本机已核对的依赖缓存和源代码中的锁文件。它不主动下载文件或执行第三方安装脚本。对于不带完整声明的 crate，先核对 `supplement.json` 或上游双许可选项。例如 convert_case 0.4.0 的锁定归档只声明 MIT，目前附的是项目后来发布的 MIT 文本，不能当作当年归档内的文件。

清单用于追踪来源与验证包内容。变更上游版本、发行平台或再分发方式时，仍需人工审查新的依赖条款、权利例外及额外素材。
