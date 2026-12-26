# 技能包和 Blender 实机接入

在项目根目录安装 [Python 依赖](../agentflow/requirements.txt)，完成原生构建或使用 Windows 包，按 [README](../README.md) 设置 owner 令牌。以下命令使用项目虚拟环境。先用独立临时工程检查 Blender，接着可以运行完整工作流测试。

```powershell
.\.venv\Scripts\python.exe scripts/blender_check.py
.\.venv\Scripts\python.exe scripts/workflow_check.py
```

第一条命令用本机 Blender 创建一个带随机对象名的立方体工程，通过真实 MCP stdio 调用验证 6 个面和 12 个三角面。第二条还需要 Strata 的 Qwen4。两者均不操作现有 Blender 窗口。

## 在自己的工作区使用

```powershell
.\.venv\Scripts\python.exe scripts/local.py --strata --workspace .runtime/work --state .runtime/strata-state --skills agentflow/skills --jobs agentflow/jobs.example.json --mcp agentflow/mcp.blender.json
```

将受信的 `sample.blend` 放在测试工作区。另开一个带相同令牌、已激活虚拟环境的终端。

```powershell
Push-Location agentflow
python -m miao.cli skills
python -m miao.cli tools
python -m miao.cli send scene "先加载 blender-audit 技能，再用 Blender MCP 检查 sample.blend，报告网格和面数。"
python -m miao.cli decide RUN_ID OP_ID FINGERPRINT allow
Pop-Location
```

将占位符换成服务返回值。检查 `pending.body` 的服务、工具名和相对路径。Blender 通过系统 PATH 查找，Windows 也会查找标准安装目录。可在[配置](../agentflow/mcp.blender.json)的 args 末尾增加 `"--blender", "绝对路径"`。`{workspace}` 作为独立参数替换为本次启动器的实际工作区。每次读取启动后台 Blender，使用出厂环境、禁用自动脚本、隔离标准输入、最多等待 25 秒。[检查脚本](../agentflow/examples/inspect_blend.py)仅提取当前场景的原始网格、对象名、帧范围和分辨率，按对象累加，未应用修改器。最多列出 50 个对象名称。使用受信工程，禁用自动脚本不能提供进程沙箱。

## 新增技能

1. 在模型可写工作区以外准备受信技能目录。按 [blender-audit](../agentflow/skills/blender-audit/SKILL.md) 示例创建 `技能名/SKILL.md`。UTF-8 YAML 头包含与目录一致的 `name` 和非空 `description`。名称用小写字母、数字和短横线。正文说明适用任务、证据和结束条件。
2. `--skills` 只加载指定目录下一级技能。启动时读取快照，工具定义只公布名称与简介。`GET /v1/skills` 返回索引和摘要。`skill_load(name)` 返回对应正文，作为普通工具结果供模型参考，读取时不会执行脚本。
3. 需要脚本时可附上[固定预检脚本](../agentflow/skills/blender-audit/scripts/check.py)同样位置的 `scripts/check.py`。加载器把源码快照作为 `skill_技能名` 预设交给 Rust，短横线转为下划线。使用当前解释器的 `-I -S -X utf8 -c`，工作目录为项目根，时限 15 秒，适用于简短的标准库预检。脚本应避免依赖 `__file__`、包环境或秘密参数。较长脚本使用单独的可信作业预设。
4. 模型须另行提出 `bg_start`，审批正文包含实际脚本。审批后用 `bg_status` 或 CLI 查询持久化日志。修改技能、命令预设后重启 AgentFlow。若脚本或参数已改变，旧审批失效。MCP 服务有独立重载命令。

[Blender MCP 服务](../agentflow/examples/blender_mcp.py)只公开 `inspect_scene`。没有开放模型提交 Python 表达式或访问任意路径的工具。Skill 不会扩大工具权限。
