# 管理扩展

在桌面「设置 → 扩展」或「更多工具 → 扩展」打开。同一系统用户的工作台共用这些设置。MCP 和 Skills 变更在重启应用后生效。插件页面无需重启。选择「移除」只删除注册信息，不会删除技能或插件源码。

## MCP 服务

- **HTTP** 适用于 Streamable HTTP。填写名称、地址和可选的 Bearer Token。远程地址需要 HTTPS。
- **本机命令** 用于 stdio。填写可执行文件路径和参数，每行一个参数，不要把整条命令粘在路径栏。
- **粘贴 JSON** 支持 `mcpServers` 和 `servers`。可配置 `headers` 或 `env`。多条配置可在预览下拉框中逐项选择。服务名称使用英文、数字、短横线或下划线。

```json
{
  "mcpServers": {
    "docs": {
      "type": "http",
      "url": "https://example.com/mcp",
      "headers": {"Authorization": "Bearer ${DOCS_MCP_KEY}"}
    }
  }
}
```

上面是示例地址。先预览并核对服务。点击「测试并获取工具」会启动本机命令或访问目标地址，初始化 MCP 并列出工具，不会调用某个具体工具。勾选允许提供给模型的工具后保存并启用。实际调用仍受工作区审批约束。服务以你的账号运行，请先审阅命令和环境变量。不要把密钥写入命令行参数。

Windows 会加密保存配置。其他系统的敏感值请使用独立的环境变量引用。管理器不会让服务借用 Miao 模型网关和工作台的内部令牌。显式传入的 `--mcp` 配置优先。未配置模型时，离线演示不启动保存的第三方服务。

## Skills

选择「添加技能」，浏览或粘贴受信任的目录。可以选择含 `SKILL.md` 的单个目录，或包含若干技能子目录的父目录。请将技能放在工作区外，目录名与 YAML 中的 `name` 相同。预览中核对名称与说明，保存并启用。工作台会从原目录读取技能，移动目录后需重新选择。

```markdown
---
name: review-notes
description: 按文件整理审查结论
---
先列出检查过的文件，再列出需要验证的问题。
```

更多说明见[技能手册](SKILLS.md)。显式传入的 `--skills` 路径优先。

## 插件页面

![插件页面示例](images/extension-page.png)

点击「插件页面 → 导入页面 → 填入示例」，预览后选择「安装并启用」。从侧栏打开示例，输入内容，核对生成的文本后选择填入对话。原草稿非空或当前会话忙时，可以复制结果。页面不会自动发送消息。

插件可提供单独的 `page.json`，也可以在原有 `miao.plugin.v1` 清单中添加 `pages` 数组。导入页面不会安装或执行同名插件程序。普通文本、指标卡、表格、表单输入和模板均由客户端原生组件渲染，不接受外部脚本、iframe 或任意系统命令。页面定义保存在当前用户配置目录的 `pages.json`，请勿在其中放入密钥。

```json
{
  "schema": "miao.page.v1",
  "id": "review-brief",
  "title": "变更审查",
  "description": "生成本次审查的要求",
  "blocks": [
    {"type":"text","text":"填写本次需要检查的目录。"},
    {"type":"metrics","items":[{"label":"检查项","value":"2"}]},
    {"type":"table","columns":["阶段","关注点"],"rows":[["修改前","复现"],["修改后","回归"]]},
    {"type":"input","key":"scope","label":"项目范围","placeholder":"例如 src"},
    {"type":"template","label":"填入草稿","text":"请只读审查 {{scope}}，列出复现方式和需要补充的测试。"}
  ]
}
```

同一页面内字段键必须唯一，模板可使用 `{{字段键}}`。相同页面 ID 再次导入时，界面会要求确认替换。源码环境可以用 `python scripts/plugin_sdk.py page-demo` 输出示例，`python scripts/plugin_sdk.py page-check` 从标准输入读取清单并校验。

[插件 SDK](PLUGIN_SDK.md) · [连接模型](MODEL_SETUP.md)
