# Beta 5 媒体工作台

在工作台中选择生成方式和种子，再提交任务。点击已完成的任务可查看预览。行星仪任务还提供可编辑的 Blender 源文件。导入支持 PNG、JPEG、GIF 和 WAV，原始文件上限 8 MiB。素材和生成提示会保存在本地，选择可信文件，提示中请勿填写凭据或私有资料。

| 生成方式 | 输入 | 输出及执行方式 |
| --- | --- | --- |
| 程序绘图 · 远山 | 种子 | CPU 直接绘制 800 × 500 PNG。同一版本、相同种子可复现。 |
| Qwen4 · 参数风景画 | 画面描述与种子 | 本机 Strata Qwen4 选择色板、日轮位置与半径、山峦层数、星星和树木的数量，再由同一个程序绘图。只支持这类风景构图。 |
| Blender · 行星仪 | 种子 | 独立 Blender 后台进程创建几何、材质、灯光和相机。CPU 渲染 720 × 576 PNG，同时保存可编辑的 .blend。 |
| 音频波形 | 16 位单声道 PCM WAV | CPU 生成 320 × 96 PNG。导入的其他 WAV 取决于播放器的解码支持。 |
| 本机 ComfyUI · 扩散模型 | 提示词、种子和预配置模型 | 仅经本机服务做文本到图像推理，固定单张 512 × 512 的标准扩散流程。默认关闭。 |

种子是 0 到 2147483647 之间的整数，默认 0。两种需要描述的方式最多接收 512 个字符，拒绝检测出的密钥和变量引用。参数绘图不会执行模型生成的程序。Qwen4 提供构图参数，不能仅凭这条链路推断本机具备通用扩散模型能力。

## 显存和任务状态

普通对话启动期间不打开媒体库、不探测显卡、不恢复媒体任务。打开工作台后，宿主读取 NVIDIA 第 0 张卡的名称、总显存、已用和空闲显存。读取失败时仍能执行 CPU 作业。任务最多同时运行两个，同一队列内最多运行一个有显存预留的任务。

ComfyUI 在提交和实际派发前都要满足可用显存至少等于预留值加 512 MiB。若显存下降导致派发被拒绝，任务记录 `insufficient_vram`，不会提交模型请求。显存检测为瞬时读数，不能阻止其他进程抢占。Qwen4 使用已有网关和生成锁，工作台不负责装载该模型，也不额外为它分配显存。

重启后的第一次媒体请求将中断中的任务标为 `unknown`，旧队列不会因新任务提交而重放。可以取消旧排队记录并重新提交。取消 Blender 任务仅终止本次启动的子进程。取消已派发的 ComfyUI 任务只停止本地等待和入库，不对共享服务发送全局中断。若出现断线或超时，请先在本机服务核对任务。

## 本地配置

媒体目录使用 AgentFlow 状态数据库同级的同名 `.media` 目录，例如 `flow.db` 对应 `flow.media`。它延续 [Beta 4 目录](MEDIA_B4.md) 的内容去重、摘要复核和来源记录，新增 `native_files` 关联表。原生文件和预览在同一事务发布。旧数据表不需重写，回退时可以保留关联表。媒体目录内有原始字节和提示词，请勿打包。

Windows 在 Program Files 下的 Blender Foundation 标准安装目录发现 Blender，其他平台使用安装命令路径。生成时使用临时目录、出厂配置、离线模式和显式脚本，不连接已打开的 Blender 窗口，不加载用户工程。

只有已经在本机运行可信 ComfyUI、且拥有兼容的单文件扩散检查点时，才需要在媒体目录中新建 `comfyui.json`。以下是配置格式示例，所列文件名是占位符。配置在第一次打开媒体库时读取，改动后重启服务。

```json
{"checkpoint":"demo.safetensors","vram_mib":6144}
```

检查点必须是简单文件名，显存声明为 1024 至 131072 之间的整数 MiB。服务地址固定为 `http://127.0.0.1:8188`，禁止代理与重定向，使用固定节点图和临时 PNG 输出。工作台不会安装、启动或下载模型。入口可用只表示配置与显存检查通过，不保证服务正在运行或检查点兼容。

## 接口

经本机服务的所有者令牌访问 `GET /v1/media`，获得 `gpu`、`adapters`、`assets` 和 `jobs`。作业按最新在前排列，`progress` 为 0 到 100，`output` 与 `native` 分别指向预览和原生资产。下表是同一路径下 POST 请求的 JSON 示例。

| 请求 | 响应 |
| --- | --- |
| `{"action":"import","data_base64":"…"}` | 新快照。传原始文件的 Base64，不带 data URL 前缀。 |
| `{"action":"submit","adapter":"pattern.v1","seed":42}` | 新快照与 `submitted_id`。行星仪使用 `blender.v1`。 |
| `{"action":"submit","adapter":"qwen-art.v1","prompt":"蓝色夜空，月亮靠左","seed":7}` | 新快照与 `submitted_id`。本机扩散适配器使用 `comfyui.v1`。 |
| `{"action":"submit","adapter":"waveform.v1","input":"资产 ID"}` | 新快照与 `submitted_id`。 |
| `{"action":"cancel","id":"作业 ID"}` | 新快照。 |
| `{"action":"preview","id":"资产 ID"}` | 返回 `id`、`mime`、`data_url`。下载改用 `download`，原生文件只能下载。 |

## 离线复测

```powershell
.\.venv\Scripts\python.exe scripts/media_b5.py --blender --output .runtime/media-b5-example
Push-Location agentflow
..\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_media_b*.py' -v
Pop-Location
```

命令要求新的输出目录，生成 `landscape.png`、`orrery.blend`、`orrery.png` 和包含摘要与 GPU 读数的 `report.json`。省略 `--blender` 只验证程序绘图。该脚本不请求模型或云服务。当前已在本机测试 NVIDIA 显存查询和独立 Blender 5.3 后台渲染。ComfyUI 使用模拟 HTTP 传输验证，未实测扩散模型推理。
