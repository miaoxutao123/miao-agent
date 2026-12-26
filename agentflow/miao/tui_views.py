"""Presentation-only helpers. Untrusted tool output is plain text, never Rich markup."""
from difflib import unified_diff
import json
import re
import time

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static


MINT = "#a7e6c4"
GOLD = "#f0ca83"
RED = "#ffad9b"
GRAY = "#91b1a5"
STATES = {
    "ready": "已受理", "inferring": "推理中", "running": "执行中", "waiting": "等待审批",
    "completed": "已完成", "unknown": "待核对", "blocked": "已阻止", "cancelled": "已取消",
    "failed": "失败", "succeeded": "成功", "timed_out": "已超时", "interrupted": "已中断",
    "delegating": "团队协作中",
    "paused": "已暂停", "active": "进行中", "pending": "待开始",
    "queued": "排队中", "ready_to_merge": "待合并", "integrating": "整合中",
    "reviewed": "复核通过", "published": "已回写", "discarded": "已清理",
}


def plain(value):
    """Strip terminal controls, including OSC and bidirectional overrides."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "\ufffd", str(value).replace("\r\n", "\n"))


def dump(value):
    return plain(json.dumps(value, ensure_ascii=False, indent=2))


def status(value):
    return STATES.get(value, plain(value))


def diff_text(lines):
    text = Text()
    added = removed = remaining = 0
    for line in lines:
        if hunk := re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line):
            remaining = sum(int(n or 1) for n in hunk.groups())
            color = GOLD
        elif line.startswith("diff --git ") or (not remaining and line.startswith(("+++ ", "--- "))):
            color = GOLD
        elif line.startswith("+"):
            color = MINT
            added += 1
        elif line.startswith("-"):
            color = RED
            removed += 1
        else:
            color = GRAY
        if remaining:
            remaining -= 2 if line.startswith(" ") else int(line.startswith(("+", "-")))
        text.append(plain(line) + "\n", color)
    if added or removed:
        text.append(f"  ＋ {added}  ", MINT)
        text.append(f"− {removed}\n", RED)
    return text


def project_usage(info):
    report = Text(plain(info["project"]) + "  /  项目累计用量\n", "bold " + MINT)
    limit = info["budget_micros"]
    if limit is not None or info["reserved_micros"] or any(m["cost_micros"] is not None for m in info["models"]):
        cap = f"{limit:,}" if limit is not None else "未设置"
        report.append(f"已结算 {info['spent_micros']:,}   预留 {info['reserved_micros']:,}   上限 {cap}   ·   微单位\n", GOLD)
        if limit is not None:
            left = limit - info["spent_micros"] - info["reserved_micros"]
            if limit > 0:
                used = min(24, round(24 * info["spent_micros"] / limit))
                committed = min(24, round(24 * (limit - left) / limit))
                report.append("█" * used, MINT)
                report.append("▒" * (committed - used), GOLD)
                report.append("·" * (24 - committed), GRAY)
                report.append(f"  {(limit - left) / limit:.0%} 已占用（含预留）\n", GRAY)
            report.append(f"可用预算 {left / 1e6:,.6f}  ·  项目币种，含预留扣减\n", MINT if left > 0 else RED)
    for m in info["models"]:
        cost = m["cost_micros"]
        label = f"已结算 {cost:,} 微单位" if cost is not None else "暂无结算金额"
        if cost is not None and info["spent_micros"] > 0:
            label += f" · 占已结算 {cost / info['spent_micros']:.1%}"
        report.append("\n" + plain(m["model"]) + "    " + label + "\n", MINT)
        report.append(f"请求 {m['requests']}   完成 {m['completed']}   已计量 {m['metered']}   "
                      f"未计量 {m['unmetered']}   待核对 {m['unknown']}\n"
                      f"输入 {m['input_tokens']:,}   输出 {m['output_tokens']:,} tokens\n", GRAY)
    return report


def remote_mcp(binding):
    """Only show the public transport metadata from the host."""
    if not isinstance(binding, dict) or binding.get("transport") != "streamable_http":
        return None
    fields = ("server", "tool", "version", "connection", "schema_sha256", "upstream_sha256", "transport")
    public = {k: binding[k] for k in fields if k in binding}
    origin = binding.get("origin")
    valid = isinstance(origin, str) and re.fullmatch(r"https?://(?:[a-z\d.-]+|\[[a-f\d:]+\])(?::\d+)?", origin, re.I | re.ASCII)
    return public | {"origin": origin if valid else "网络目标未知"}


def variable_request(body):
    """Only the host can choose a destination. Hide all extra transport data."""
    binding, args = body.get("binding") or {}, body["arguments"]
    origin, ref, query = binding.get("origin"), binding.get("ref"), args.get("query")
    if not (isinstance(ref, str) and args.get("ref") == ref and isinstance(query, str)
            and re.fullmatch(r"\{\{secret:(project|agent|temporary):[A-Z][A-Z0-9_]{0,63}\}\}", ref)
            and isinstance(origin, str) and re.fullmatch(
                r"https://(?:[a-z\d.-]+|\[[a-f\d:]+\])(?::\d+)?(?:/[^\s?#\\\u202a-\u202e\u2066-\u2069]*)?",
                origin, re.I | re.ASCII)):
        return None
    result = {"ref": ref, "origin": origin, "query": query}
    if re.fullmatch(r"[a-fA-F0-9]{16,64}", str(binding.get("revision"))):
        result["revision"] = binding["revision"]
    return result


def variable_scope(body):
    request = variable_request(body)
    if not request:
        return Text("无法核对变量引用或网络目标，请拒绝本次调用。\n", RED)
    text = Text("变量授权 · 仅本次    variable_request\n", "bold " + GOLD)
    text.append("网络目标  " + plain(request["origin"]) + "\n", GOLD)
    text.append("变量引用  " + request["ref"] + "\n", MINT)
    text.append("批准后，宿主将取出密钥，向上述服务认证并发送以下查询。仅批准本次调用。\n", GOLD)
    return text.append("查询正文  ", MINT).append(dump(request["query"]) + "\n")


def public_operation(op):
    body = op["body"]
    if body["name"] == "variable_request":
        fields = {k: op[k] for k in ("id", "fingerprint", "expires", "state") if k in op}
        return fields | {"body": {"name": body["name"], **(variable_request(body) or {})}}
    if body["name"].startswith("mcp__") and (remote := remote_mcp(body.get("binding"))):
        return op | {"body": body | {"binding": remote}}
    return op


def remote_receipt(message):
    content = message.get("content")
    if message.get("role") != "tool" or not isinstance(content, str) or '"mcp"' not in content:
        return None
    try:
        data = json.loads(content)
    except ValueError:
        return None
    if isinstance(data, dict) and (meta := remote_mcp(data.get("mcp"))):
        return data | {"mcp": meta}


def receipt_text(view, events):
    if pending := view.get("pending"):
        view = view | {"pending": public_operation(pending)}
    reports, rows = [], []
    for event in events:
        if event["kind"] == "message" and (receipt := remote_receipt(event["body"])):
            meta = receipt["mcp"]
            result = receipt.get("result")
            output = ("\n\n".join(result) if isinstance(result, list) and all(isinstance(s, str) for s in result)
                      else dump(result))
            state = "成功" if receipt.get("status") == "ok" else status(receipt.get("status", "unknown"))
            reports.append(plain(f"远程回执  ·  {meta.get('server')} / {meta.get('tool')}  ·  "
                                 f"{meta['origin']}  ·  {state}\n{output}"))
            event = event | {"body": event["body"] | {"content": json.dumps(receipt, ensure_ascii=False)}}
        rows.append(event)
    return "\n\n".join([*reversed(reports), dump(view), dump(rows)])


def plugin_scope(body):
    """Only the host's operation binding describes the selected server. Arguments are data."""
    binding = body.get("binding") or {}
    version = plain(binding.get("version") or "未提供").replace("\n", " ")
    server = plain(binding.get("server", ""))
    tool = plain(binding.get("tool", ""))
    text = Text(f"MCP · 单次授权    {server} / {tool}  ·  版本 {version}\n", "bold " + GOLD)
    if remote := remote_mcp(binding):
        text.append("网络目标  " + remote["origin"] + "  ·  Streamable HTTP\n", "bold " + GOLD)
        text.append("允许后，以下参数将发送给远程服务。请确认其中没有密钥或私人信息。\n", GOLD)
        if isinstance(body["arguments"].get("query"), str):
            text.append("查询正文  ", MINT).append(dump(body["arguments"]["query"]) + "\n")
    text.append("连接 " + plain(binding.get("connection",""))[:12] +
                "    工具定义 " + plain(binding.get("schema_sha256",""))[:12] + "\n", GRAY)
    return text


def approval_text(op, events=()):
    body = op["body"]
    if body["name"] == "create_landscape":
        text = Text("本机 Qwen4 · 参数风景画  /  仅批准本次生成\n", GOLD)
        text.append("宿主将提交以下描述，完成后可在桌面端「媒体工作台」预览和导出 PNG。\n\n")
        text.append("画面描述  ", MINT).append(dump(body["arguments"].get("prompt")))
        return text.append(f"\n\n操作  {op['id']}\n指纹  {op['fingerprint']}\n", GRAY)
    if body["name"] == "variable_request":
        return variable_scope(body).append(f"\n操作  {op['id']}\n指纹  {op['fingerprint']}\n", GRAY)
    args = body["arguments"]
    text = Text()
    for path, variant in body.get("binding", {}).get("resolutions", {}).items():
        choice = ("手动合并  " + variant["merged_sha256"][:12] if isinstance(variant, dict)
                  else "整份文件采用 " + variant)
        text.append(plain(f"{path}  ·  {choice}\n"), GOLD)
    if source := body.get("binding", {}).get("source_run"):
        text.append("回写至主工作区  ·  来源运行 " + plain(source) + "\n", GOLD)
    labels = {"apply_patch":"修改文件", "edit_files":"批量修改", "write_file":"新建文件",
              "rollback_changes":"回滚变更", "bg_start":"启动作业", "bg_kill":"终止作业",
              "ssh_exec":"远程执行", "ssh_job_start":"远程作业", "ssh_job_kill":"终止远程作业"}
    target = args.get("target", "local")
    label = labels.get(body["name"], "工具调用")
    plugin = body["name"].startswith("mcp__")
    if plugin:
        text.append(plugin_scope(body))
        remote = remote_mcp(body.get("binding"))
        if not remote:
            text.append("仅批准本次参数，插件以当前用户权限运行。重载后需重新核对。\n", GOLD)
    else:
        text.append(label + "  ·  " + ("本机" if target == "local" else plain(target)), "bold " + MINT)
    text.append("   " + plain(body["name"]) + "\n", GRAY)
    if body["name"] in ("edit_files", "apply_patch"):
        text.append(source_history(events))
    if plugin:
        if remote and isinstance(args.get("query"), str):
            other = {k: v for k, v in args.items() if k != "query"}
            if other:
                text.append("其他参数\n", MINT).append(dump(other))
        else:
            text.append("调用参数\n", MINT).append(dump(args))
    elif body["name"] in ("apply_patch", "write_file", "edit_files"):
        for edit in args.get("edits", [args]):
            name = plain(edit["path"])
            old = edit.get("old", "")
            new = edit["new"] if "new" in edit else edit["content"]
            text.append("\n" + name, MINT)
            if expected := edit.get("expected_sha256"):
                text.append("  新文件" if expected == "new" else "  原文 " + plain(expected[:12]), GRAY)
            text.append("\n")
            text.append(diff_text(unified_diff(old.splitlines(), new.splitlines(), "a/" + name,
                                               "b/" + name, lineterm="")))
    elif body["name"] == "rollback_changes":
        text.append("\n即将撤销这批文件变更\n", GOLD)
        for file in body["binding"]["files"]:
            creating = file["before_sha256"] is None
            text.append("  删除新建文件  " if creating else "  恢复原文  ", RED if creating else MINT)
            text.append(plain(file["path"]) + "\n")
    elif body["name"] == "bg_start" and args.get("profile") in ("python_unittest", "pytest", "go", "cargo", "npm", "tsc"):
        binding = body.get("binding", {})
        targets = binding.get("targets")
        text.append(plain(args["profile"]) + "  ·  ", MINT)
        text.append("定向测试  " + plain("、".join(targets)) + "\n" if targets else "全量检查\n", MINT)
        if command := binding.get("command"):
            text.append("执行命令  " + plain(json.dumps([command, *binding.get("args", [])], ensure_ascii=False)) + "\n")
        if identity := binding.get("identity"):
            text.append("执行身份  " + plain(identity) + "\n")
        text.append("\n将在本机执行项目的测试或检查。请先确认你信任这些代码。\n", GOLD)
    else:
        text.append(dump(body))
    text.append(f"\n\n操作  {op['id']}\n指纹  {op['fingerprint']}\n", GRAY)
    return text


def model_role(body):
    roles = {"approval": "智能监督", "approval_prediction": "独立预测", "approval_review": "强模型复核", "review": "复核",
             "plan": "规划", "work": "执行", "source_locate": "函数定位", "source_draft": "生成提案"}
    return roles.get(body.get("phase"), body.get("agent", "模型"))


SOURCE_EVENTS = {"source_selection", "source_retry", "source_fallback", "prepared_proposal"}
FORMATS = {"block":"代码块", "literal":"字面值", "condition":"条件", "append_branches":"补充分支", "numbered":"按行号编辑"}


def source_step(kind, body):
    if kind == "source_selection":
        text = Text("定位函数  ·  " + plain("、".join(body["names"])), "bold " + MINT)
        text.append("  " + plain(body["version"][:12]), GRAY)
        for row in body.get("locations", []):
            text.append(plain(f"\n  {row['path']}:{row['line']}–{row['end']}  {row['name']}"))
        targets = dict(zip(body["sites"], body.get("locations", [])))
        for dep in body.get("dependencies", []):
            title = "调用方" if dep["kind"] == "caller" else "被调函数"
            owner = dep if dep["kind"] == "caller" else targets.get(dep.get("via"))
            location = f"{owner['path']}:{dep['call_line']}" if owner else f"第 {dep['call_line']} 行"
            text.append(plain(f"\n  {title}  {dep['name']}  {dep['path']}:{dep['line']}–{dep['end']}"
                              f"  ·  调用点 {location}"), GRAY)
        return text
    if kind == "prepared_proposal":
        return Text(f"已组装提案 · {len(body['versions'])} 个文件", MINT)
    if kind == "source_retry":
        strategy = [FORMATS.get(body[key], body[key]) for key in ("from", "to")]
        title = f"第 {body['attempt']} 次提案  ·  " + " → ".join(strategy)
    else:
        title = model_role(body) + "未完成，转常规编码"
    reason = "无法采用本次定位或提案" if body["reason"] == "unusable_draft" else body["reason"]
    return Text(plain(title + "  ·  " + reason), GOLD)


def source_history(events):
    text = Text()
    for event in events:
        if event["kind"] in SOURCE_EVENTS:
            if not text:
                text.append("\n自主修复  ·  定位仅供参考，授权以本次差异为准\n", "bold " + MINT)
            text.append(source_step(event["kind"], event["body"])).append("\n")
    return text


def coding_recovery(body):
    labels = {"read_repeated":"重复读取", "edit_refocused":"重新引导提案", "old_repaired":"对齐原文",
              "version_changed":"文件版本变化", "match_required":"需重新定位"}
    text = Text(labels.get(body["kind"], "编码恢复"), "bold " + GOLD)
    if path := body.get("path"):
        text.append(" · " + plain(path))
        if line := body.get("line"):
            text.append(f":{line}")
            if body.get("end", line) > line:
                text.append(f"–{body['end']}")
    if body.get("count", 0) > 1:
        text.append(f" · {body['count']} 次")
    if version := body.get("sha256"):
        text.append(" · " + plain(version[:12]), GRAY)
    if reason := body.get("reason"):
        text.append("\n  " + plain(reason), GRAY)
    return text


def timeline(events):
    """A worker has one row. Show the parent's final answer below the evidence."""
    text, agents = Text(), {}
    def report():
        text.append("\n协作进度\n", "bold " + MINT)
        for name, agent in agents.items():
            route = " · " + agent["model"] if agent.get("model") else ""
            text.append(plain(f"  {name}{route}  {status(agent['state'])}  {agent['task']}\n"))
            if result := agent.get("answer") or agent.get("error"):
                text.append(plain(result) + "\n", GRAY)
        text.append("\n")
        agents.clear()

    for e in events:
        kind, b = e["kind"], e["body"]
        if kind == "message":
            if b["role"] == "tool":
                if receipt := remote_receipt(b):
                    meta = receipt["mcp"]
                    text.append(plain(f"    远程回执  ·  {meta.get('server')} / {meta.get('tool')}  ·  "
                                      f"{meta['origin']}  ·  F8 查看结果\n"), GRAY)
                continue
            if b["content"]:
                user = b["role"] == "user"
                text.append("›  你\n" if user else "◆  Miao\n", "bold " + (GOLD if user else MINT))
                text.append(plain(b["content"]) + "\n\n")
        elif kind == "parallel_context":
            if tasks := b.get("tasks"):
                text.append("继承 " + plain("、".join(t["id"] for t in tasks)) + "\n", MINT)
                text.append("  " + plain("、".join(b["files"])) + "\n", GRAY)
            if previous := b.get("previous_attempt"):
                text.append("前次失败依据  " + plain(previous["analysis"]["summary"]) + "\n", GOLD)
                text.append(plain(previous["note"]) + "\n", GRAY)
        elif kind in SOURCE_EVENTS:
            text.append("  ↳ ").append(source_step(kind, b)).append("\n")
        elif kind == "coding_recovery":
            text.append("  ↳ ").append(coding_recovery(b)).append("\n")
        elif kind == "dispatched":
            text.append("  ↳ " + plain(b["name"]) + "\n", GRAY)
        elif kind == "tool_result":
            ok = b["status"] == "ok"
            text.append("    " + {"ok": "✓ 已收到回执", "denied": "× 已拒绝"}.get(b["status"], "× 执行失败") + "\n",
                        MINT if ok else RED)
        elif kind == "checkpoint":
            text.append("  ✓ 已压缩历史 · " + plain(b.get("trigger", "")) + "\n", GRAY)
        elif kind == "team_plan":
            for task in b["tasks"]:
                agents[task["agent"]] = task | {"state": "queued"}
        elif kind == "team_agent":
            agents[b["agent"]] = b
        elif kind == "team_summary" and agents:
            report()
        elif kind in ("model", "team_model"):
            usage = b.get("usage") or {}
            count = usage.get("total_tokens")
            role = model_role(b)
            suffix = f"  ·  {count:,} tokens" if isinstance(count, int) else ""
            text.append(plain(f"  ◇ {role}  ·  {b['model']}{suffix}\n"), GRAY)
        elif kind == "auto_decision":
            label = "隔离编辑已代批" if b["allowed"] else "转为人工"
            text.append("  " + label + "  ·  " + plain(b["reason"]) + "\n", MINT if b["allowed"] else GOLD)
        elif kind == "engineering":
            for row in b.get("findings", []):
                text.append(plain(f"  ◇ {row['source']}  {row['path']}:{row['line']}  {row['message']}\n"), GOLD)
        elif kind == "job_reconciliation":
            text.append("  ✓ 已核对原作业\n" if b["found"] else "  ◇ 未确认原作业\n", GOLD)
        elif kind == "project_context" and b.get("items"):
            text.append("  相关代码\n", MINT)
            for item in b["items"]:
                text.append(plain(f"    {item['path']}:{item['line']}  {item['name']}\n"), GRAY)
        elif kind in ("change", "isolated_change"):
            label = "副本变更" if kind == "isolated_change" else "变更"
            text.append("  " + label + " " + plain(b["change_id"]) + "\n", MINT)
            for file in b["files"]:
                text.append("    " + plain(file["path"]) + "\n", GRAY)
        elif kind == "rollback":
            text.append("  已撤销变更 " + plain(b) + "\n", MINT)
        elif kind == "test_started":
            text.append("  测试  ·  " + plain(b["job_id"]) + "\n", GOLD)
        elif kind == "test_result":
            ok = not b.get("error") and b.get("state") == "succeeded" and b.get("exit_code") == 0
            outcome = "通过" if ok else ("未发现测试" if b.get("error") == "no_tests" else "未通过")
            scope = {"targeted": "定向", "full": "全量"}.get(b.get("scope"), "")
            text.append(f"  {scope}测试{outcome}  ·  退出码 {b.get('exit_code', '—')}  ·  F4 查看日志\n", MINT if ok else RED)
            if b.get("targets"):
                text.append("    " + plain("、".join(b["targets"])) + "\n", GRAY)
            for field in ("error", "stdout_tail", "stderr_tail"):
                if b.get(field):
                    text.append(plain(b[field]).rstrip() + "\n", GRAY)
    if agents:
        report()
    return text


class Picker(ModalScreen):
    """Filter sessions, runs, jobs or commands. Return the selected payload."""
    BINDINGS = [("escape", "dismiss", "关闭")]

    def __init__(self, heading, rows):
        super().__init__()
        self.heading, self.rows = heading, rows
        self.matches = rows

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(self.heading, classes="heading")
            yield Input(placeholder="输入筛选 · ↓ 选择 · Enter 打开 · Esc 返回", id="search")
            yield OptionList(*(Text(plain(title)) for title, _ in self.rows), id="choices")

    def on_input_changed(self, event):
        needle = event.value.casefold()
        self.matches = [r for r in self.rows if needle in r[0].casefold()]
        options = self.query_one(OptionList)
        options.clear_options().add_options([Text(plain(title)) for title, _ in self.matches])
        options.highlighted = 0 if self.matches else None

    def append_rows(self, rows):
        """Late tool results should preserve the filter and the highlighted command."""
        needle = self.query_one(Input).value.casefold()
        extra = [r for r in rows if needle in r[0].casefold()]
        self.rows = self.rows + rows
        self.matches = self.matches + extra
        if extra:
            options = self.query_one(OptionList)
            options.add_options([Text(plain(title)) for title, _ in extra])
            if options.highlighted is None:
                options.highlighted = 0

    def on_key(self, event):
        if event.key == "down" and isinstance(self.focused, Input):
            event.stop()
            self.query_one(OptionList).focus()

    def on_input_submitted(self):
        if self.matches:
            self.dismiss(self.matches[0][1])

    def on_option_list_option_selected(self, event):
        self.dismiss(self.matches[event.option_index][1])

    def action_dismiss(self):
        self.dismiss()


class Details(ModalScreen):
    """Only an explicitly opened approval screen has Y/N bindings."""
    BINDINGS = [("escape", "back", "返回")]

    def __init__(self, heading, content, op=None, *, confirm=None):
        super().__init__()
        self.heading, self.content, self.op = heading, content, op
        self.confirm = confirm

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(Text(plain(self.heading)), classes="heading")
            with VerticalScroll(id="details-pane"):
                yield Static(self.content, id="details", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                if self.op:
                    yield Button("D 完整参数", id="raw", compact=True)
                    yield Static("", id="expires")
                    yield Button("N 拒绝", id="deny", compact=True)
                    yield Button("Y 允许一次", id="allow", compact=True, classes="accent")
                elif self.confirm:
                    yield Button(self.confirm, id="confirm", compact=True, classes="accent")

    def on_mount(self):
        self.query_one("#details-pane").focus()
        if self.op:
            self.expiry()
            self.set_interval(1, self.expiry)

    def expiry(self):
        left = max(0, self.op["expires"] - int(time.time()))
        self.query_one("#expires", Static).update(f"{left} 秒" if left else "已过期")
        self.query_one("#allow").disabled = not left
        return left > 0

    def on_button_pressed(self, event):
        event.stop()
        self.select(event.button.id)

    def on_key(self, event):
        if self.op and event.key in ("y", "n", "d"):
            event.stop()
            self.select({"y":"allow", "n":"deny", "d":"raw"}[event.key])

    def select(self, key):
        if key == "back":
            self.dismiss()
        elif key == "raw" and self.op:
            self.app.push_screen(Details("完整参数与绑定  /  Esc 返回审批", Text(dump(public_operation(self.op)))))
        elif key == "confirm":
            self.dismiss(True)
        elif key == "deny" or key == "allow" and self.expiry():
            self.dismiss(key == "allow")

    def action_back(self):
        self.dismiss()


class JobLog(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("v", "refresh_status", "刷新"),
                ("l", "page", "下一页"), ("h", "previous", "上一页"), ("e", "channel", "切换流"),
                ("t", "tail", "跟随尾部")]

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.remote = job["target"] != "local"
        self.stream = "stdout"
        self.log_offset = self.next_offset = 0
        self.follow = False
        self.pages = []
        self.reading = None

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(Text(plain(f"作业  /  {self.job['profile']}  ·  {self.job['target']}")), classes="heading")
            yield Static(self.job["job_id"], id="job-state", markup=False)
            with VerticalScroll(id="log-pane"):
                yield Static("读取中…", id="log", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("V 刷新", id="refresh_status", compact=True)
                yield Button("E 切换流", id="channel", compact=True)
                if not self.remote:
                    yield Button("H 上页", id="previous", compact=True, disabled=True)
                    yield Button("L 下页", id="page", compact=True, disabled=True)
                yield Button("T 跟随", id="tail", compact=True)

    def on_mount(self):
        self.set_interval(2, self.refresh_tail)
        self.action_refresh_status()

    def refresh_tail(self):
        if self.follow and self.reading.is_finished:
            self.action_refresh_status()

    def action_tail(self):
        self.follow = not self.follow
        self.query_one("#tail", Button).label = "T 暂停" if self.follow else "T 跟随"
        self.action_refresh_status()

    def action_previous(self):
        if not self.follow and self.pages:
            self.log_offset = self.pages.pop()
            self.action_refresh_status()

    def on_button_pressed(self, event):
        event.stop()
        getattr(self, "action_" + event.button.id)()

    def action_back(self):
        self.dismiss()

    def action_page(self):
        if not self.remote and not self.follow and not self.query_one("#page").disabled:
            self.pages.append(self.log_offset)
            self.log_offset = self.next_offset
            self.action_refresh_status()

    def action_channel(self):
        self.stream = "stderr" if self.stream == "stdout" else "stdout"
        self.log_offset = self.next_offset = 0
        self.pages.clear()
        self.action_refresh_status()

    def action_refresh_status(self):
        if not self.remote:
            self.query_one("#page").disabled = True
            self.query_one("#previous").disabled = self.follow or not self.pages
        self.reading = self.run_worker(self.load(), exclusive=True)

    async def load(self):
        path = "jobs/" + self.job["job_id"]
        s = await self.app.request(path)
        if not s:
            self.query_one("#log", Static).update("作业暂时无法读取。按 V 刷新。")
            return
        if self.remote or self.follow:
            data = s[self.stream + "_tail"]
            source = ("远端" if self.remote else "本机") + ("跟随尾部" if self.follow else "尾部")
        else:
            out = await self.app.request(f"{path}/logs?stream={self.stream}&offset={self.log_offset}")
            if not out:
                self.query_one("#log", Static).update("日志暂时无法读取。按 V 刷新。")
                return
            self.next_offset = out["next_offset"]
            self.query_one("#page").disabled = not self.log_offset < self.next_offset < s[self.stream + "_bytes"]
            data, source = out["text"], f"{self.log_offset}–{self.next_offset} B"
        receipt = {"ok": "已收到启动回执", "unknown": "启动待核对"}.get(self.job.get("receipt"), "")
        code = s.get("exit_code")
        label = f"{status(s['state'])} · 退出码 {code if code is not None else '—'} · {self.stream} · {source}"
        checked = "已核对 " + time.strftime("%H:%M:%S")
        self.query_one("#job-state", Static).update(f"{self.job['job_id']}   {receipt}\n{label} · {checked}")
        self.query_one("#log", Static).update(plain(data) or "暂无输出")
        pane = self.query_one("#log-pane", VerticalScroll)
        if self.follow:
            pane.scroll_end(animate=False)
        else:
            pane.scroll_home(animate=False)
