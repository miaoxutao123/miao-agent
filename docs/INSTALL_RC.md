# 1.0.0 · 当前用户的本地安装与回滚

Miao 保留便携用法。需要并列保存多个正式包时，可以用[安装脚本](../scripts/install_rc.py)管理本机版本。它只检测本地文件，不访问更新服务器，不自动下载或执行新版本，也不添加快捷方式、注册表项或开机任务。

## 首次安装

先从受信渠道取得 Windows x64 便携 ZIP，并通过独立渠道核对期望的 SHA-256。用已经信任的安装器执行下面的命令。如果首次使用包中的安装器，先在可信系统终端比对 ZIP 摘要，一致后再解压并执行里面的 `Miao-Install.cmd`。同目录下的校验文件只能用来检查传输损坏，无法单独证明发布者身份。

```powershell
$zip = "E:\Downloads\miao-agent-1.0.0-windows-x64.zip"
$expected = Read-Host "可信发布渠道提供的 64 位 SHA-256"
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) { throw "SHA-256 不一致" }
.\Miao-Install.cmd install $zip --sha256 $expected
```

默认安装到 `%LOCALAPPDATA%\Programs\MiaoAgent`。要使用其他安装位置，可在首次安装时加 `--root "E:\MiaoAgent"`。应选新的空目录，避免放在项目或便携版目录中。请用当前用户正常运行，不需要管理员权限。首次安装不会导入其他便携目录中的历史或凭据。

安装完成后，以下示例中的 `$homeDir` 是自己的安装目录。启动和更新都从它的顶层入口进入。首次装入的版本还提供管理器运行时，不要单独删除任何版本目录。

```powershell
$homeDir = Join-Path $env:LOCALAPPDATA "Programs\MiaoAgent"
& "$homeDir\Miao-Install.cmd" status
& "$homeDir\Miao.cmd" --workspace "E:\Projects\demo" --both
```

## 更新

```powershell
& "$homeDir\Miao-Install.cmd" check "E:\Downloads"
$zip = Read-Host "新版本 ZIP 的完整路径"
$expected = Read-Host "新版本受信 SHA-256"
& "$homeDir\Miao-Install.cmd" install $zip --sha256 $expected
```

`check` 只按照文件名和版本顺序列出候选，任何文件都不会被安装。关闭所有工作台、终端及后台任务，再执行 `install`。管理器核对压缩包的 SHA-256、目录边界、版本元数据和关键文件。仅接受带管理器的 RC1 或后续同格式便携版。源码包和验收包不能安装。缺少运行时、目录穿越、重复条目、符号链接、私有状态、夹带环境文件都会使解包失败。

新包在同一磁盘的临时目录中解压，旧应用代码不会被覆盖。激活前先复制上一版本停机后的 `.runtime`，再以一次原子文件替换切换 `installation.json` 中的版本。环境很大时请预留额外磁盘空间。包含外部链接的状态目录不能自动复制。管理器检测管理入口的运行标记和默认状态目录的项目锁，无法检测绕过管理器启动且不持有默认锁的进程。

## 状态与配置

| 位置 | 行为 |
|---|---|
| `workspace\` | 真实项目内容，所有版本共同使用。已有受信工作区仍可用 `--workspace` 指定 |
| `config\` | 用户配置，升级和回滚均不覆盖。自定义网关 JSON 可经 `--config` 指向此处 |
| `config\.env` | 由用户自行管理。顶层启动器读取受支持的供应商变量，环境中已有的值优先。不会执行配置中的命令 |
| `releases\版本号\.runtime\` | 当前版本的本机历史、任务、私有状态及可选模型目录。每次升级复制一份，保留旧版原件 |
| `installation.json` | 当前版本、上一版本和各版本的已核对归档摘要 |

缺少 Strata 配置时，默认入口会改用版本目录下的 `.runtime/demo` 练习目录，原项目保持不变。手动同时传入 `--offline --workspace` 时会使用指定项目，审批操作仍会影响文件。

支持的配置变量为 `MIAO_STRATA_KEY`、`MIAO_OPENAI_KEY`、`MIAO_KIMI_KEY`、`MIAO_GEMINI_KEY`、`MIAO_PIEXIAN_KEY` 和 `ANYSEARCH_API_KEY`。不要将配置或历史放到发行包内。不要把版本目录直接当作工作区，或修改发行包中的自带配置来保存个人设置。管理入口不支持自行覆盖 `--state`。已存在的私有配置不会自动合并到升级版代码里。

## 回滚

退出应用后运行以下命令。

```powershell
& "$homeDir\Miao-Install.cmd" rollback
& "$homeDir\Miao-Install.cmd" status
```

回滚仅在最近两次激活之间切换，保留两边的状态。旧程序会读取旧版本最后退出时的本机状态，升级后产生的对话仍留在新版本中。再次回滚可切回。**工作区文件、外部作业、订单和系统配置不会随回滚撤销。** 重启旧版本后先检查文件差异和未完成任务，避免误用旧批准。回滚不会自动降级数据库或将两边的写入合并。

每个并列版本都保留私有数据副本。遗忘、撤销、凭据删除在不同快照之间不自动同步。存在敏感历史或长期任务时，升级前请先独立[备份状态](STATE.md)并记录外部任务状态。需要移除时，先确认默认工作区、配置和每一版历史已妥善备份，再自行管理安装目录。安装器不提供自动清理旧版的操作。

## 验收

[临时目录自测](../scripts/install_rc_check.py)验证安装、升级、运行时拒绝切换、错误摘要和坏包、旧数据库保留、独立新架构副本、回滚再切回、配置和工作区保留。默认使用不含实际可执行程序的合成文件。可加 `--zip` 和 `--sha256` 在另一个临时目录解包验证真实便携版，不启动新程序。

```powershell
python -B -X utf8 scripts/install_rc_check.py
```
