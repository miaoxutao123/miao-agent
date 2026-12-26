# 1.0 Beta 9 · 跨应用任务与长期记忆

## 启动

在 Windows x64 上启动本机 Strata 与 Qwen4，从应用根目录选择入口。`--workspace` 指定独立受信工程，`--both` 同开 App 和 TUI。便携版不附用户凭据、模型权重或第三方软件。

| 启动方式 | 本次启用的服务 |
|---|---|
| `Miao.cmd` | 本机对话、表单操作、项目记忆及 Windows 语音 |
| `Miao-Google.cmd --both` | 在本机模式下开放 Google 官方嵌入、合成及转写，逐次确认 |
| `Miao-Local-KB.cmd --google` | 本机向量及重排，另提供 Google 官方服务。参见 [CPU 环境](BETA6.md) |
| `Miao-Voice.cmd --google` | 本机 SenseVoice 和可选 Google 语音，参见[语音模型](VOICE_B8.md) |
| `Miao-Pie.cmd` | 原有 pie-xian 模型及单独凭据 |
| `Miao.cmd --cloud` | 独立的四模型预算配置，OpenAI 经 `127.0.0.1:10808` |

`--google` 与 `--pie` 可并列使用。原有 `--cloud` 与其他媒体和向量配置分开运行。

### Google 官方接入

在应用根目录私有 `.env` 或当前进程环境中提供 `MIAO_GEMINI_KEY`。不会搜索目标工作区的环境文件。只有网关取得模型凭据，直连官方 `generativelanguage.googleapis.com`，使用 `x-goog-api-key` 请求头。数据外发前需单次确认。供应商实际价格以账单为准。

| 指定模型 | 入口与实测 |
|---|---|
| `gemini-embedding-2` | 知识库选择 Google 官方，或在向量 CLI 使用 `--model embed-google --allow-cloud`。图文音视频 3072 维，重复 8 项全复用，同类二选一命中 5/6 |
| `gemini-3.8-flash-tts` | 选择云端合成和音色后确认。普通话测试语音长 1.78 秒，24 kHz 单声道 |
| `gemini-3.5-transcribe` | 逐次确认选定的一件 WAV。上述测试语音转写逐字一致 |

官方 `embed-google` 和中转 `embed-gemini` 使用不同的地址、请求头、别名和索引版本。详见 [Google 嵌入协议](https://ai.google.dev/gemini-api/docs/embeddings)、[配置](../gateway/config.google.example.json)和[语音实现](VOICE_B9.md)。麦克风仅支持手动开始的本机识别，唤醒词只在本次录音内生效。未用真人语音设备。文字查 440 Hz 连续音仍误选噪声，纯色短片不代表复杂视频表现。

## 1　跨应用验证

App「桌面感知」按窗口单独授权。Ctrl + Alt + F8 指定目标，Ctrl + Alt + F9 停止后续步骤。输入操作目标，另在专用字段提供待写入文字。核对 Windows 原生确认框后执行。只支持[限定的普通输入框和预览按钮](DESKTOP_B9.md)。切换窗口不会复用内容、票据或已派发动作。已执行的步骤无法自动撤销。

四个真实软件围绕同一固定面板进行一次跨应用验收。浏览器是通用控件执行器，另外三站使用各自的原生接口。

1. Microsoft Visio 16 在独立不可见的 COM 实例中画图。保存后重新打开，测得外形 120 × 80 毫米、孔距 90 × 50 毫米、厚 4 毫米。图纸已移除本机 Office 作者信息。
2. Qwen4 在本机选择 Chrome for Testing 的 Part number 和 Preview。Rust 给定之前由图纸生成的编号，核对用户授权范围和字段原值，填写后再读取新出现的预览标记。测试分支只对临时配置中的离线页注入固定许可，未点击真人确认框。另测接管、按钮移位、旧预览和错误结果，均不重复点击。
3. Blender 5.3 后台脚本根据实际回读值创建模型，导出 STL，重新打开 .blend 核验几何和体积。
4. KiCad 10.0.8 CLI 核对板框、钻孔、STEP 与 STL。修复了首轮导出少 0.07 毫米厚度的问题。四个 6 毫米非金属化孔位置一致，DRC 无错误或警告。该[机械样板](KICAD_B9.md)没有电子功能，不用于生产。

该评测只能证明固定样例可以接续。首次本机请求超时，预热后问句还出现过空计划。改进字段与内容分离的规划提示后，从新目录重跑通过。真实物理接管与任意业务界面仍需单独测试。

## 2　长期记忆和自主学习

在「项目记忆」开启本机召回与建议。可固定、合并、查看历史，恢复会生成新版本。回答中按来源反馈「有用」「有误」或撤销。错误版本暂停召回，更正需独立确认。自动候选来自用户偏好和受信测试回执。插件可以绑定真实本机运行提交经验建议。以上能力不会修改模型权重，也不会授予工具权限。遗忘会删除该主题的各版记录和反馈，历史对话及备份仍在。详见[记忆机制](MEMORY_B9.md)和[插件 SDK](PLUGIN_SDK.md)。

五会话 Qwen4 实测覆盖候选、投票去重、改错、服务重启、恢复、插件经验复用和遗忘。恢复同样内容后旧引用仍失效。四个检索性问题都答对随机编号并附上了匹配依据。

| 词面检索题集 | 首次测试 | 修改后同题复测 |
|---|---|---|
| 60 题开发集 | 有答案首位 48/48，仅返回正确项 30/48，无答案误召回 6/12 | 48/48、48/48、0/12 |
| 另编 24 题 | 有答案首位 15/16，无答案误召回 3/8 | 16/16、0/8 |

第二组在首轮调参后编写。观察首次结果后又改进了属性相同、对象不同的筛选，因此最终成绩属于回归。以上为合成词面测试，不能视为新语料泛化率。

## 3　创作与语音

媒体面板选中本机图片，填写目标，生成并采用双方案之一。TUI 用 V。采纳仅修改草稿，外部出图需另行核对。本轮在出图上限为 0 时生成了两份保留猫和纸飞机的提示，未新建云端出图任务。参阅[双方案](CREATION_B9.md)。语音面板支持本机短语唤醒、分段、打断和单次授权云端处理，详见[语音](VOICE_B9.md)。

## 4　离线复核与复跑

解压验证包后在应用根目录执行第一条，可离线复算回执和核验实际几何。下两条供源码环境复测，输出均需使用新文件。

```powershell
.\runtime\python.exe scripts/assessment_b9.py --folder .\verification-1.0.0-beta.9 --output .\replayed.json
.\.venv\Scripts\python.exe scripts/learning_check_b9.py --output .\learning.json
.\.venv\Scripts\python.exe scripts/recall_holdout_b9.py --output .\queries.json
```

[整链脚本](../scripts/crossapp_b9.py)需要带 pywin32 的独立系统 Python、可自动化的 Visio、本机 Strata、测试版 Chrome、Blender、KiCad 和本次源码编译的 Rust 测试二进制。用本机路径替换下方占位文字。运行会显示专用测试浏览器。测试程序限定固定的合成零件和临时配置，不能替换成私人文件。

```powershell
cargo test --locked --manifest-path desktop/Cargo.toml --no-run
.\.venv\Scripts\python.exe scripts/crossapp_b9.py --office-python (Get-Command python).Source --native-tests "上一步输出的测试程序路径" --blender "Blender 程序路径" --kicad-cli "KiCad CLI 程序路径" --output .\new-panel-test
```

[四模型评审](../scripts/team_b9.py)核对固定输入后只向云端传合成数值和要求，不上传文件。外部[嵌入](../scripts/google_embed_b9.py)、[语音](../scripts/voice_check_b9.py)及四模型脚本均需显式 `--live`，可能产生费用。
