# 编码工具与回滚

v0.7.0 沿用 [miao.tools.v1](CONTRACTS.md)。AgentFlow 负责绑定模型提出的参数、展示审批和保存回执。Rust Runner 按受信配置执行固定动作。文件操作以工作区为根，Git 不参与写入或回滚。

## 初始化

Python 启动 Runner 时传入工作区和受信 Python 解释器的绝对路径。`initialize.params` 可包含以下设置。

```json
{
  "git_path": "D:/Git/cmd/git.exe",
  "jobs_dir": "D:/MiaoState/jobs",
  "changes_dir": "D:/MiaoState/changes",
  "profiles": {},
  "test_profiles": {}
}
```

`test_profiles` 由 AgentFlow 按[预设目录](TEST_PROFILES.md)填充。映射值含 `binding`（`command`、`args`、`timeout_ms`）、固定环境 `env` 和可选的 `low_integrity` 布尔值。与普通预设同名时拒绝初始化。私有工作树分别使用各自的 `jobs_dir` 和 `changes_dir`。

`git_path` 是工作区外的可执行文件绝对路径，缺省时 Git 查询返回 `git_unavailable`。`changes_dir` 保存撤销记录，须位于工作区之外。省略该字段的独立管道客户端仅在 Runner 存活期间保留记录。AgentFlow 持久运行时使用 `<state>/changes`。工具参数中不能另行指定解释器、Git 路径或状态目录。

## 文件访问边界

Rust 读取普通文件时检查实际打开的文件句柄，拒绝符号链接、Windows 重解析点、带多个硬链接的文件和非普通文件。`glob` 与 `grep` 会跳过这些条目。涉及工作区的调用会重新比对根目录规范路径。撤销还会检查变更目录、提交标记与清单文件，避免经由链接读取镜像。上述检查不提供跨进程文件系统锁。执行期间请勿并发替换目录或修改清单。

## 查询 Git

| 调用 | 成功结果 |
|---|---|
| `git_status {}` | `status` 为 porcelain v1 文本，首行 `##` 标注分支，后续两列依次表示暂存区和工作区状态，`??` 表示未跟踪。`truncated` 表示截断 |
| `git_diff {}` | `staged` 为已暂存差异，`unstaged` 为尚未暂存的已跟踪文件差异，`truncated` 为两段截断标记的逻辑或。未跟踪文件内容用 `read_file` 查询 |

两项免审批，只接受空对象。工作区根目录须有常规 `.git` 目录，或已双向登记的 Git linked worktree 文件。普通子目录不会向父目录查仓库，返回 `not_git_repository`。子模块内部状态不展开。

查询使用固定的 `--git-dir=.git` 和 `--work-tree=.`，禁用可选锁、分页、文件监控、钩子、外部差异程序、textconv 和网络取回。Runner 清除继承环境，跳过全局和系统 Git 配置，并把仓库中登记的 clean 和 process 过滤器置空。因此依赖外部过滤器的文件可能显示为原始内容差异。每段最多 16 KiB，每条 Git 子命令超时 4 秒。两段差异来自两次查询，其他进程可能在期间改动文件。

## 批量编辑

`edit_files` 对整个 `edits` 数组申请一次审批。下例使用模型侧的 `read` 占位符，AgentFlow 会在审批前用本轮成功的 `read_file` 回执填入完整 SHA-256。直接调用 Runner 时已有文件必须传实际摘要。

```json
{
  "edits": [
    {"path":"calc.py","old":"return x - y","new":"return x + y","expected_sha256":"read"},
    {"path":"test_calc.py","old":"","new":"import unittest\nfrom calc import add\n\nclass TestAdd(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(add(2, 3), 5)\n","expected_sha256":"new"}
  ]
}
```

- 每批 1 至 16 个文件，每个路径只允许一次编辑。相对路径用斜线分隔，父目录须存在。拒绝点开头的路径组件、父级跳转、链接和 Windows 重解析点。每份原文及结果均限 2 MiB 的 UTF-8 无 NUL 文本，AgentFlow 另限制一次工具参数最多 65,536 字节。
- 已有文件按完整原始内容的 64 位小写十六进制 SHA-256 匹配。`old` 必须非空且恰好命中一次，重叠匹配也会报 `ambiguous_edit`。全 CRLF 文件可用 LF 多行片段替换。新建文件要求 `expected_sha256="new"`、`old=""`，目标必须不存在。
- `write_file`、`apply_patch` 也使用相同撤销机制。成功结果的 `change_id` 等于原工具 `operation_id`。`files` 数组逐项返回 `path`、`before_sha256`（新建时为 `null`）、`sha256` 和 `bytes`。两个单文件工具保留顶层 `sha256` 与 `bytes`。

## 撤销和中断

`rollback_changes {"change_id":"原变更编号"}` 单独审批。Runner 校验工作区绑定、镜像摘要和所有文件现状。若任一目标已被改动、移走或换成链接，整批返回 `conflict`，不撤销其他文件。通过后恢复每个原文件的完整内容，并删除本批创建且内容仍相符的文件。返回原 `change_id`、`rolled_back=true` 和每个 `path` 的 `sha256`、`bytes`。删除后的摘要为 `null`，长度为 0。重复撤销返回 `already_rolled_back`。

Runner 在 `changes/<change_id>/manifest.json` 保存工作区、前后全文和摘要，写完全部文件后生成 `applied`，撤销后生成 `rolled_back`。先预检整批，再逐文件复核与替换。执行时发生失败，按相反顺序尝试补偿已完成的部分，补偿前仍会校验版本。`compensation_failed` 表示有文件需人工核对。跨文件操作没有文件系统级原子性，进程异常中断也可能只完成一部分。若只有清单、没有成功标记，请比对清单与实际文件，避免直接重发。文件内容和日志可能包含敏感信息，请妥善保存状态目录，参见[离线快照](STATE.md)。

AgentFlow 对 `unknown` 写入提供[只读核对](RECOVERY.md)。核对按原目录、原审批和镜像摘要逐文件检查，标记与实际版本分别展示。没有自动补写或重发。

## 执行测试

`bg_start {"profile":"python_unittest"}` 需要独立审批，在工作区根目录执行以下固定参数，超时 60 秒，标准输入关闭。工作区中的测试代码默认以当前用户权限运行，审批前请检查测试及其导入的模块。

```text
<受信 Python> -I -B -X utf8 -m unittest discover -s . -p test*.py
```

Runner 直接传参，`test*.py` 由 unittest 解析。AgentFlow 还可为已登记的 Python 预设传入单个目标，例如 `{"profile":"python_unittest","targets":["test_calc.py"]}`。Runner 自行派生固定参数并在作业回执中保留 `targets`。低完整性测试的回执包含 `identity="low"`。作业目录、进程树、查询、日志及取消沿用[本机作业](JOBS.md)。AgentFlow 等待终态并记录退出码和日志尾部，零项测试也会报告失败。测试代码自身产生的写入不在文件编辑撤销记录内。

## 开发回归

在 `tools` 目录执行 `cargo fmt --check` 和 `cargo test --locked`。测试环境的 PATH 需提供 Git 和 Python。用例只在临时目录建立仓库和工作区，覆盖 Git 双区差异、linked worktree、过滤器禁用、版本冲突、补偿、重启撤销和真实 unittest 执行。
