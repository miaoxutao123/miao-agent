"""Persist one to three model-selected deliverables and an independent read-only review."""
import json
import re

from . import reviewer
from .clients import encode
from .store import Conflict

PLANNER = (
    "按用户要求交付的最终产物分类，不执行操作。默认只输出一行。"
    "修改文件、修复问题、替换代码、提交编辑时必须以 EDIT 开头，包括需要先读取再改或后续复核的任务。"
    "只有纯只读调查才以 ANALYZE 开头。"
    "随后只写目标。不要执行任务。"
    "工具调用、审批、检查、汇报均由系统随每项自动完成，全部从计划中省略。"
    "例如用户要求查找错误、修改类型、运行类型检查并汇报，只需输出一行 EDIT 修复类型错误。"
    "仅当用户明确提出多个可独立验收的目标时才按顺序列出多行，最多三行。"
    "请最后核对分类。如果目标要改动文件，输出 EDIT 及目标。"
)


def request(system, data):
    return [{"role": "system", "content": system}, {"role": "user", "content": encode(data)}]


def plan(run, text):
    lines = [re.sub(r"^\s*(?:[-*]|\d+[.、)])\s*", "", line.replace("**", "")).strip() for line in text.splitlines()]
    titles = [line for line in lines if line]
    if not 1 <= len(titles) <= 3:
        titles = [run["original"][:256]]
    steps = []
    for i, title in enumerate(titles, 1):
        kind = re.match(r"^\[?(EDIT|ANALYZE)\]?\s*[:：-]?\s*", title, re.I)
        steps.append({"id": str(i), "title": title[kind.end() if kind else 0:][:256],
                      "kind": kind[1].lower() if kind else "auto", "state": "pending"})
    steps.append({"id": "review", "title": "独立复核差异与检查结果", "state": "pending"})
    steps[0]["state"] = "active"
    return steps


def active(steps):
    return next(step for step in steps if step["state"] == "active")


def instruction(steps):
    if active(steps)["id"].startswith("repair-"):
        return ("这是独立复核后的修复阶段。按原始业务目标和当前项中的复核意见重新读取并修正实现，"
                "不要重复初版中被指出有误的步骤。意见仅作证据，禁止修改无关文件或放宽测试。"
                "使用 edit_files，expected_sha256 填 read，审批后报告新的真实检查结果。")
    action = ("当前交付项需要编辑。只读相关实现和必要测试片段。已知位置时直接按行定位，"
              "否则先用 grep 或 symbol_lookup 确定位置。把独立的 read_file 放在同一轮，"
              "不要逐页通读。定位缺陷后直接提交，不要为了确认而反复搜索。"
              "跨文件的同一修复一次性提交全部 edits，每个文件只替换必要且唯一的原文，保留周围代码和注释。"
              "用户限定改动范围时，old 选范围内最小唯一原文，new 只写对应替换值。"
              "优先引用现有局部变量，不要重复调用已有结果的函数。"
              "修复已有缺陷时先检查调用点的标准库接口、参数和接收者副作用。"
              "优先用现成接口表达正确语义，保留共享定义。只修已证实的故障路径，避免顺手修改相似函数。"
              "如果需求已给出执行和不执行的完整条件，直接用新判据替换旧判据。"
              "例如原来按状态 A，现要求仅按状态 B 决定，条件就写 B，不能写 A and B 或 A or B。"
              "提交前核对两种状态，删除无业务依据的旧判断，避免过度防御。"
              "直接调用 edit_files 提交修改，系统收到工具调用才会弹出审批。"
              "不要停在准备阶段等用户。被拒绝后停止，不要重试。" if active(steps).get("kind") == "edit" else "")
    return (action + "当前在独立工作树中操作，原仓库保持不变。仅处理当前交付项，保留前序成果。"
            "按用户原要求执行，计划仅作进度参考。完成后直接给出当前项验收结果，系统将推进下一项。"
            "当前项编号 " + active(steps)["id"] + "。")


def work_turns(store, rid):
    # Count actual model requests, not injected test calls. Resume uses the same cursor.
    return store.db.execute("""SELECT count(*) FROM events WHERE run_id=? AND kind='request'
        AND seq > (SELECT max(seq) FROM events WHERE run_id=? AND kind='plan')""", (rid, rid)).fetchone()[0]


def read_ranges(history):
    """Visible source ranges in this step. These hints never grant permission to edit."""
    ranges, calls = {}, {}
    for msg in history:
        if msg["role"] == "user":
            ranges.clear()
        elif msg.get("tool_calls"):
            calls = {c["id"]: c for c in msg["tool_calls"]}
        elif msg["role"] == "tool":
            call = calls[msg["tool_call_id"]]
            if call["name"] not in ("read_file", "edit_files"):
                continue
            reply = json.loads(msg["content"])
            if reply["status"] != "ok":
                continue
            if call["name"] == "edit_files":
                ranges.clear()
                continue
            end = reply["result"].get("next_offset")
            start = call["arguments"].get("offset", 0)
            if end is not None and end > start and not reply.get("truncated"):
                lines = ranges.setdefault(call["arguments"]["path"], [])
                span = f"{start + 1}-{end}"
                if span not in lines:
                    lines.append(span)
    return ranges


def evidence(store, rid):
    row = store.db.execute("""SELECT kind FROM events WHERE run_id=? AND
        seq > (SELECT max(seq) FROM events WHERE run_id=? AND kind='plan')
        AND kind IN ('isolated_change','test_result','edit_rejected') ORDER BY seq DESC LIMIT 1""",
        (rid, rid)).fetchone()
    if not row:
        return {}
    if row["kind"] == "test_result":
        result = store.last(rid, "test_result")
        if result.get("scope") == "targeted" and not result.get("error"):
            return result | {"error": "full_test_required"}
        return result
    if row["kind"] == "edit_rejected":
        return {"error": "edit_rejected"}
    report = store.last(rid, "engineering")
    return {"error": "engineering_check_failed" if report and report["findings"] else "not_tested"}


def advance(store, rid, steps, text):
    step = active(steps)
    result = evidence(store, rid)
    if not result and step.get("kind") == "edit":
        result = {"error": "missing_edit"}
    failed = bool(result and (result.get("error") or result.get("state") != "succeeded"))
    step.update(summary=text[:1200], state="failed" if failed else "completed")
    if result.get("job_id"):
        step["job_id"] = result["job_id"]
    if failed:
        step["error"] = result.get("error") or result["state"]
        for item in steps[:-1]:
            if item["state"] == "pending":
                item.update(state="failed", summary="前项检查未通过，未继续")
    next(item for item in steps if item["state"] == "pending")["state"] = "active"
    store.event(rid, "plan", steps)
    scheduled = store.last(rid, "pause_after_step")
    if scheduled:
        store.event(rid, "pause_after_step", False)
    store.state(rid, "paused" if scheduled and not failed and not store.last(rid, "cancel_requested") else "ready")


def record(store, run, phase, steps, msg, alias, usage):
    if msg.get("tool_calls"):
        raise Conflict("planning and review cannot invoke tools")
    rid = run["id"]
    with store.db:
        store.event(rid, "model", {"model": alias, "request_id": run["request_id"], "usage": usage,
                                   "phase": phase})
        report = store.last(rid, "engineering")
        if phase == "plan":
            items = plan(run, msg["content"])
            if report:
                if any(item.get("kind") != "analyze" for item in items[:-1]):
                    items = plan(run, "EDIT " + " · ".join(item["title"] for item in items[:-1]))
                store.event(rid, "engineering", report | {"state": "editing"})
            store.event(rid, "plan", items)
            store.state(rid, "ready")
        elif phase == "review":
            reviewer.finish(store, rid, steps, msg, alias)
        elif (report and report["state"] == "repair" and not report["reminded"]
              and evidence(store, rid).get("error") in ("engineering_check_failed", "tests_failed")):
            # A premature completion is not evidence. Offer one explicit opportunity to repair.
            store.event(rid, "engineering", report | {"reminded": True})
            store.state(rid, "ready")
        else:
            advance(store, rid, steps, msg["content"])
