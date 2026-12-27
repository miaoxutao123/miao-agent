# MiaoAgent 1.1.0 · Windows x64

## 安装和启动

- **图形安装器**　双击 `MiaoAgent-1.1.0-Setup-x64.exe`。文件内含完整便携包，无需在安装时下载 Python、Node.js 或语言服务。安装位置为当前用户的 `%LOCALAPPDATA%\Programs\MiaoAgent`。成功后可从开始菜单或桌面快捷方式打开。安装器不申请管理员权限，不注册后台服务。
- **便携版**　完整解压 `miao-agent-1.1.0-windows-x64.zip` 到可写的本地短路径，再双击根目录 `Miao.exe`。单独复制该入口无法启动。仍可用 `Miao.cmd` 查看控制台输出，或使用 `Miao-TUI.cmd`、`Miao-Both.cmd`。
- 图形入口需要 .NET Framework 4.8、[WebView2](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) 和 [Visual C++ x64 运行库](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)。模型和外部应用需自行配置。首次打开可从「模型与 API」选择服务，未配置时使用离线演示。

## 版本管理

先关闭所有窗口和后台作业，备份 `.runtime`、工作区与配置。图形安装会先验证嵌入 ZIP 的 SHA-256，调用随包的版本管理器再次核对摘要、版本和条目，再并列安装。旧版安装器创建的目录也可使用本版安装程序升级。不要手动删除 `releases` 下的旧目录。

```powershell
$root = Join-Path $env:LOCALAPPDATA 'Programs\MiaoAgent'
& "$root\Miao-Install.cmd" status
& "$root\Miao-Install.cmd" rollback
```

只有存在上一版时才能切换。再次 rollback 可切回另一版。图形入口随活动版本切换。升级和回滚不撤销工作区变更，也不回滚当前用户共享的网关配置。便携目录不自动迁移到安装版，详见[状态备份](STATE.md)与[安装管理器](INSTALL_RC.md)。

本版为当前用户解压式安装，在开始菜单写入快捷方式，并可选桌面快捷方式。没有写入系统卸载列表。移除前请停机并备份安装根目录下的 `workspace`、`config` 和各版本的 `.runtime`。确认个人数据已另存后，可手动移除快捷方式及安装目录。不要将删除整个安装目录当作升级步骤。

## 代码签名

本次本地开发包使用 MiaoAgent 专用开发证书，签名覆盖图形安装器、`Miao.exe`、桌面客户端、Go 网关和 Rust 工具。第三方运行库保留原始文件。配套公开证书 `MiaoAgent-Development.cer` 只用于比对签名者。不要将开发证书加入受信任根来消除提示。

开发证书不能提供公开受信的发行者身份，Windows 可能提示未知发布者。时间戳用于确认签名时间，不能替代受信任的代码签名证书。参见微软[签名选项](https://learn.microsoft.com/en-us/windows/msix/package/signing-package-overview)与 [SignTool 文档](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)。公开分发前，应在正式签名环境重新签名并重建所有载荷、摘要和验收材料。

在 PowerShell 中核对下载文件。对照从受信渠道取得的摘要和证书指纹；仅凭同一下载目录中的附件无法独立证明作者身份。

```powershell
Get-FileHash -Algorithm SHA256 .\MiaoAgent-1.1.0-Setup-x64.exe
Get-AuthenticodeSignature .\MiaoAgent-1.1.0-Setup-x64.exe |
    Select-Object Status, StatusMessage, SignerCertificate, TimeStamperCertificate
```

## 从源码构建

按[开发手册](../HANDBOOK.md#从源码构建)先构建 Go、Rust 和桌面应用。用有权使用的代码签名身份和微软 SignTool。下列命令使用 CurrentUser 个人证书库的证书指纹，不需要把私钥写入项目。`$cache` 指向依赖缓存，`$timestamp` 指向所用 RFC 3161 服务。

```powershell
python scripts/windows_build.py launcher
python scripts/windows_build.py sign-app --thumbprint $thumbprint --timestamp $timestamp
python scripts/package.py --runtime-cache $cache
python scripts/windows_build.py setup
python scripts/windows_build.py sign-setup --thumbprint $thumbprint --timestamp $timestamp
```

没有签名身份时可跳过两个签名命令，得到未签名构建。修改应用程序后必须按顺序重新打包再签安装器。图形安装器位于 `dist/v1.1.0/windows`，从 1.1.0 起与便携版一起发布。复制签名后的安装器到附件目录，将其 SHA-256 纳入 `release-SHA256-1.1.0.txt`，再按[发行流程](CI_CD.md)复核。
