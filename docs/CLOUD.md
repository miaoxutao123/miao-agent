# Qwen4、Kimi Coding 与 OpenAI 协同

v0.16.0 可在启动进程中设 `MIAO_KIMI_REGION=global` 选择 `https://api.kimi.ai/coding/v1/chat/completions`。未设或指定 `cn` 时保持国内官方地址。供应商密钥分别由网关读取。区域是明确配置，不在请求失败时自动切换。`kimi_proxy` 和 `openai_proxy` 分别接受带端口的回环 HTTP 或 SOCKS5 URL，不允许携带用户名或密码。`via_proxy` 按实际模型分别报告。

默认使用本机模型。启用此配置需要本机 Strata 和独立的云端凭据。只在允许把相关上下文提供给所选供应商的工作区中使用。切换同一会话的模型会把可见历史、必要工具定义和结果随请求送到新模型。独立复核会提供差异、任务说明和测试证据。

## 启动与检查

在应用安装根目录的 `.env` 中分别放入 `MIAO_KIMI_KEY`、`MIAO_OPENAI_KEY`，每行一个 `名称=值`。也可只设置同名进程变量，进程变量优先。建议把应用目录与工作区完全分开。`.env` 留在本机，升级时不要打包。客户端、Python 服务与 Runner 不继承云凭据。启动器只解析两个专用值，固定端点与模型名，忽略其他行，不执行文件。不会从待编辑仓库加载密钥，不使用通用 `OPENAI_API_KEY`。

```powershell
python scripts/multimodel_check.py --check-credentials
python scripts/studio.py --cloud --both --workspace E:\Projects\Sample
```

`cloud_ready` 只检查凭据存在且相互独立。离线模式与 `--strata` 不会读取应用 `.env`。`--cloud` 是单独的显式选项，固定使用[配置文件](../gateway/config.cloud.json)，启动器生成的状态配置只包含变量名。开发服务可用 `python scripts/local.py --cloud --workspace ... --state ...`，按 [README](../README.md) 先设置本机服务令牌。

## 选择模型

| 可见别名 | 网关协议 | 适用工作 | 本配置并发 |
|---|---|---|---|
| qwen4 | Strata Chat Completions | 默认主模型、计划、执行、复核 | 1 |
| k3.2-flash | Kimi Coding Chat Completions | 纯文本分工、审核同一份证据 | 1 |
| gpt-6.1-terra | OpenAI Responses | 文件读取、工具与独立执行 | 1 |
| gpt-6.2-sol | OpenAI Responses | 综合判断、复核与独立执行 | 1 |

四个角色默认仍指向 Qwen4。项目总并发为 3，等待队列为 6。Kimi 默认使用国内端点 `https://api.kimi.com/coding/v1/chat/completions`。本配置将它作为文本成员，任务需求和证据由上游提供。OpenAI 使用 `https://api.openai.com/v1/responses`。详见[Responses 工具回合与边界](RESPONSES.md)。云模型的本地窗口上限配置为 65,536，按字节保守估算。多模型任务不自动改用名单外的模型。需要为独立编码成员分配模型时，先做[分配预览](ROUTING.md)。

## 用量和预算

- `cloud` 项目的账本限额为 1 美元，按同一状态目录累计。模型目录的输入、输出单价以每百万 token 的微美元表示。短上下文估算采用 [Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) 的 2 / 10 美元以及 [Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra) 的 1 / 5 美元。网关预留与结算不包含供应商缓存细分、折扣或税费，实际以账户账单为准。
- `subscription=true` 代表按订阅使用。此处 Kimi 的增量单价配置为零，仍统计请求数和 token。五小时窗口与剩余额度由服务商管理，网关没有账户剩余额度信息。遇到明确拒绝按失败返回，无自动切换或循环重试。
- 每次验收脚本创建独立临时账本，1 美元上限按单次验收生效。不同状态目录之间不共享限额。该限制不能替代供应商设置的总额度。

## 合成任务验收

```powershell
python scripts/multimodel_check.py --kimi --cross-review --output .runtime/kimi.json
python scripts/multimodel_check.py --cloud --cross-review --output .runtime/cloud.json
```

两个命令独立运行。第一条只向 Kimi 发出切换、只读文本协作和复核请求。第二条在同一会话切换四个模型，Qwen4 规划及汇总，Terra 读取随机文件，Flash 改写单词，Sol 计算数值。脚本核对实际模型事件、结果与文件摘要，再让 Qwen4 和 Sol 分别评审同一份隔离修改，核对模型分配及费用约束。双审意见不一致时保留每张票。脚本不发布修改。只将本次通过核验的 JSON 作为联测证据。

## OpenAI 连接与限流

随包 `gateway/config.cloud.json` 将 `openai_proxy` 设为 `http://127.0.0.1:10808`。使用前打开本机支持 HTTP CONNECT 的代理。Go 网关通过隧道连接 `api.openai.com:443` 并验证 TLS。仅绑定 `MIAO_OPENAI_KEY` 的官方 OpenAI 请求使用这条线路。Strata 直接连接。Kimi 默认直连，可以单独使用 `kimi_proxy`。没有读取系统代理或自动回退直连的逻辑。其他机器可在可信配置中调整回环地址与端口，也可去掉该字段使用直连。客户机无需接触代理密码。

可用 `Test-NetConnection 127.0.0.1 -Port 10808` 检查本机监听，再用 `curl.exe --proxy http://127.0.0.1:10808 -sS -o NUL -w "%{http_code}" https://api.openai.com/v1/models` 检查链路。匿名请求返回 401 表明已到达鉴权入口，账户和模型权限仍以带凭据的联测为准。排查时不输出请求头、正文或密钥。

模型目录的 `via_proxy` 只表示配置的线路。上游限流提供有效 `Retry-After` 时，目录附带该别名的 `retry_at`。网关在冷却期拒绝新派发，预览跳过这一别名。冷却仅保存在当前网关进程内，不能代表订阅余额，也不会自动重放已发请求。

## 显式预检改选

`config.cloud.json` 另提供 `role:resilient`，顺序为 Terra、Qwen4。默认四个角色仍使用本机模型。该角色可以向 OpenAI 提交上下文，需获得相应许可。`python scripts/failover_check.py --cloud --output .runtime/failover.json` 在单独的临时账本设置极小上限，检查 Terra 的预估费用不满足时只有本机模型产生生成记录。`python scripts/multimodel_check.py --cloud --cross-review` 另测真实切换、协作、双审和各别名终态。两项应分开判读。
