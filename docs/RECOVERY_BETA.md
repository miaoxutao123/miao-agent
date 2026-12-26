# 编码时的重复读取与旧文恢复

适用于 `code` 和 `isolated` 运行。模型继续使用 `read_file`、`edit_files` 和 `expected_sha256=read`。无需修改工具协议或升级数据库。

## 重读如何收敛

每次读取仍由 Rust 返回实际内容和 SHA-256。AgentFlow 把成功回执的路径、版本、起止行写入 `read_version`，按运行和当前步骤合并同一文件版本的已读范围。计划推进、成功写入或回滚会清空本步骤恢复用的行范围。文件版本变化时，旧范围立即失效。早期版本缺少行号的记录不参与范围判断。

第一次重复覆盖已读范围时，模型收到复用原文的提示。连续两次重复后，下一次推理暂停提供 `read_file`。模型仍可补查其他证据、提出修改或说明缺口。模型坚持调用暂停的工具时，运行进入 `blocked`，不会派发这次读取。读到新范围或新版本会重置重复次数。

## 旧文如何恢复

新提案进入队列之前，服务根据当前运行的读取回执核对路径和版本。它在绑定的工作区内检查文件摘要和全文件唯一性，支持两种对齐。

- 文件采用统一换行符时，允许把另一种统一的 LF 或 CRLF 对齐到文件格式。
- 单行修改中，模型对旧文、新文使用了相同的行首缩进。如果去掉该缩进后的旧行正文只对应一个完整源行，就保留源行缩进，替换正文。

对齐后的旧文必须在文件中精确且唯一，包括重叠匹配，并且完整落在已读范围内。不会自动修改内部空白、标点、条件表达式或选取多个相似分支中的一个。只要批次内有一项已经证实无法定位，整批都不应用对齐结果。对应工具返回 `failed / ambiguous_edit`，附带原因及最多三段来自该版本已读行的上下文。模型需要重新提出修改，重提继续消耗正常轮次预算。提示中的近似行只供定位。

缺少可信读取、版本已变、路径不满足本机检查条件时，不尝试对齐。原有的版本检查、审批、执行冲突处理仍生效。所有对齐都在生成审批指纹前完成。经过确认的提案仍需按原有审批策略取得授权。重启、审批与执行不会改写待审内容。审批期间再次修改文件会触发版本冲突。

## 事件与复测

运行事件接口 `GET /v1/runs/{id}/events` 的 `coding_recovery` 事件包含 `kind`、`path`、`sha256` 和 `reason`。行号从 1 起，含首尾。终端与桌面可直接展示历史事件。

| kind | 含义 | 附加字段 |
| --- | --- | --- |
| read_repeated | 同版本范围重复 | line、end、count |
| edit_refocused | 本轮暂停读取工具 | line、end、count |
| version_changed | 观察到新版本 | line、end |
| old_repaired | 新提案已按原文件对齐 | line、end、request_id |
| match_required | 无法唯一定位，需要重提 | request_id、context |

在仓库根目录使用已构建的本机 Rust 工具与 Python 虚拟环境运行以下测试。

```powershell
. .\local-toolchain.ps1
$env:PYTHONPATH = (Resolve-Path agentflow/tests).Path
$python = (Resolve-Path .venv/Scripts/python.exe).Path
Push-Location agentflow
try {
    & $python -m unittest -q test_edit_recovery test_coding test_auto_approval test_smart_approval test_isolated_flow test_patch_equivalence20
} finally {
    Pop-Location
}
```

测试使用脚本化模型回包、真实 API 和临时工作区内的 Rust Runner，验证恢复、版本冲突、重启、歧义及审批边界。模型自主解决率需另做实机评测。
