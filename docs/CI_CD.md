# 持续集成与发行

## 查看 CI

[检查工作流](../.github/workflows/check.yml)在推送、拉取请求或手动触发时运行。Windows 和 Ubuntu 各执行两组任务。同一分支新提交会取代旧检查。

| 任务 | 内容 |
|---|---|
| check | 桌面前端、声明清单、首次启动、Go 测试和 vet、Rust、AgentFlow 全量回归、状态与重启恢复。在 Linux 上额外制作并复核源码包 |
| quality | TOMLKit 与 TOML 编解码、离线质量、工程样本、历史缺陷、盲修复和候选比较。每组单独报告状态 |

评测失败后，余下的独立评测仍会运行。任意一项失败会使所属任务失败。打开对应 GitHub Actions 运行，在 Artifacts 下载 `quality-windows-latest` 或 `quality-ubuntu-latest`。完整套件含 7 份 JSON 和 6 份 HTML，保留 14 天。只收集 `dist/ci-reports` 下面的报告，不上传私有状态或整个缓存。

Windows 常规测试使用宿主默认 MSVC，隔离工程评测使用与便携发行版相同的 Windows GNU 工具链。CI 使用 Python 3.12，便携版使用 3.14。TOMLKit 的两个基线必须重现相同的已知失败。旧日期子类在 3.13 前后表现不同，只允许相应解释器的指定异常，意外通过也会失败。TUI 交互测试等待目标页面挂载后才访问控件。

## 复核现有发行版

进入 GitHub Actions 的 **miao-release**，从 main 选择 Run workflow，填入已有正式标签（例如 `v1.0.0`），保持 `publish` 关闭。默认只读。GitHub 产生正式发布事件时也会触发只读复核。

本机可对同一组下载文件离线执行以下命令。目录中只放对应版本的发布附件（1.0.0 为四个，1.1.0 起为五个），仓库需包含对应 Git 标签。

```powershell
python -B scripts/release_check.py --tag v1.0.0 --assets dist/v1.0.0/assets
```

核验范围包括三个 ZIP 和新版安装器的 SHA-256、安装器内嵌便携包与独立下载的逐字节一致性、验收包内的摘要与安装记录、源码包逐文件比对 Git 标签、便携版中共享文件与版本、运行时、隐私路径、第三方声明和 Windows 二进制格式。核验不会运行附件中的代码。检查结果不能证明二进制可复现，也不能替代代码签名、密钥与截图的人工复核。

## 交付新版本

1. 按[开发手册](../HANDBOOK.md#制作交付包)准备当前版本，在 main 上确认对应提交的 `miao-check` 已通过。使用指向该提交的正式标签。不要覆盖已发布的标签。
2. 在 GitHub 为该标签准备草稿，写好发布说明，附上经过隐私复核的五个文件。以 `X.Y.Z` 表示版本数字，文件名为 `miao-agent-X.Y.Z-windows-x64.zip`、`miao-agent-X.Y.Z-source.zip`、`verification-X.Y.Z.zip`、`MiaoAgent-X.Y.Z-Setup-x64.exe` 和 `release-SHA256-X.Y.Z.txt`。后者按每行“十六进制 SHA-256、两个空格、文件名”列出前四项。验收目录下的 `packages.txt` 绑定两个发行包，`SHA256SUMS.txt` 覆盖验收目录其余文件。
3. 确认要对外发布时，从 main 手动运行 **miao-release**，填入该标签并勾选 `publish`。只有这项任务请求仓库内容写权限。它核验 CI、标签和草稿附件，临发布前再次检查提交及草稿元数据，发现变化就停止。不会创建新标签、重传附件或修改现有正式版。
4. 在发布页复核说明和下载链接。需要重新验证时使用默认只读模式。

检查失败时先看具体步骤及报告，修复后在新提交上重新运行。发布操作不会跳过失败项或把已发布版本改回草稿。
