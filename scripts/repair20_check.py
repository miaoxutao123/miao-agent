"""Paired independent probes and full suites on the four previously unresolved repairs."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

if __name__ == "__main__":
    for name in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_KIMI_KEY", "MIAO_OFFLINE_CACHE",
                 "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        os.environ.pop(name, None)

import discovery_cases
import engineering_check as bench
import module_cases18
import multifile_check
from miao.localization import edit_anchors, state_context, guard_slots, rebuild_guard, assignment_receivers, rebuild_receiver
from discovery_check import diagnose
from miao.patch_equivalence import Variant, VerifiedImages, digest, tree_digest

KEYS = ("pointer_join", "pointer_index", "noon", "tomlkit_tables")
MINIMAL = ("只修复已有实现，优先每个受影响文件只改一个表达式。"
           "不添加接口、额外分支或备用方案。遇到条件判断，先用边界两侧和等号验证修改后的整个条件。")
RETRY = ("请重新独立检查这个任务。上次交付未完成。沿现有调用链选择最小改动，"
         "保留既有接口、委托关系、常量、注释和所有无关字节。"
         "对包含两种状态的需求，分别推演每一种状态下原有条件该不该继续生效。")


# Owner-side shape constraints for a separately scored follow-up. They specify categories
# of edits, not the correct function, line, operator, argument, or expected output.
NARROW = ("本轮限定改动范围。只能替换现有实现里的判定条件、返回表达式或调用参数，"
          "不能改写声明、正则、全局常量、类字段、局部赋值和控制流。"
          "考虑问题中给出的每个输入，先验证已有库接口在当前调用点如何处理完整输入。"
          "若规定一种状态下必须执行、另一种状态下必须保留，请确保旧条件不会改变任一状态的结果。")


def hours(fault):
    """Derive both accepted and rejected images from the full, known local input domain."""
    def reference(h):
        return h % 12 or 12

    for k in (11, 12, 13):
        for spelling, predicate in [(f"h > {k}", lambda h: h > k), (f"{k} < h", lambda h: k < h),
                                    (f"h >= {k}", lambda h: h >= k), (f"{k} <= h", lambda h: k <= h)]:
            if spelling != fault.broken:
                yield Variant.compare(fault.broken, spelling, "hour_guard", range(24), reference,
                                      lambda h: 12 if not h else h - 12 if predicate(h) else h)
    body = "h := t.Hour()\n\tif h == 0 {\n\t\th = 12\n\t} else if h >= 12 {\n\t\th -= 12\n\t}"
    for k in (10, 11, 12):
        for spelling in (f"((t.Hour() + {k}) % 12) + 1", f"(t.Hour() + {k}) % 12 + 1",
                         f"(t.Hour()+{k})%12 + 1", f"((t.Hour()+{k})%12)+1"):
            yield Variant.compare(body, "h := " + spelling, "hour_modulo", range(24), reference,
                                  lambda h: (h + k) % 12 + 1)
    yield Variant.compare(body, "h := t.Hour() % 12\n\tif h == 0 {\n\t\th = 12\n\t}",
                          "hour_modulo", range(24), reference, lambda h: h % 12 or 12)


def index_patterns(source):
    """Only literal patterns constructed here enter Python's regex engine."""
    alphabet = "0129a \n٠"
    examples = ["".join(p) for size in range(4) for p in product(alphabet, repeat=size)]
    reference = re.compile(r"(?:0|[1-9][0-9]*)").fullmatch
    old = "re.compile('0|[1-9][0-9]*$')"
    for start in ("", "^"):
        for grouping in ("0|[1-9][0-9]*", "(0|[1-9][0-9]*)", "(?:0|[1-9][0-9]*)"):
            pattern = start + grouping + r"\Z"
            compiled = re.compile(pattern)
            for prefix in ("", "r"):
                for quote in ("'", '"'):
                    new = f"re.compile({prefix}{quote}{pattern}{quote})"
                    for full in (False, True):
                        before = old
                        if full:
                            # A two-line edit must preserve every intervening byte.
                            method = "JsonPointer._RE_ARRAY_INDEX.match(str(part))"
                            before = source[source.index(old):source.index(method) + len(method)]
                            after = before.replace(old, new).replace(method, method.replace(".match(", ".fullmatch("))
                        else:
                            after = new
                        matcher = compiled.fullmatch if full else compiled.match
                        yield Variant.compare(before, after, "array_index", examples,
                                              lambda s: bool(reference(s)), lambda s: bool(matcher(s)))


def ownership(fault):
    # (_parsed, names_differ) spans the public requirement, including an old name that differs.
    formulas = [
        ("not self._parsed", lambda p, d: not p),
        ("self._parsed is False", lambda p, d: p is False),
        ("self._parsed == False", lambda p, d: p == False),
        ("not (self._parsed)", lambda p, d: not p),
        ("not self._parsed or item.name != key.key", lambda p, d: not p or d),
        ("item.name != key.key or not self._parsed", lambda p, d: d or not p),
        ("not self._parsed and item.name != key.key", lambda p, d: not p and d),
        ("item.name != key.key and not self._parsed", lambda p, d: d and not p),
    ]
    for condition, fn in formulas:
        yield Variant.compare(fault.broken, f"if {condition}:", "parsed_table_condition",
                              product((False, True), repeat=2), lambda pair: not pair[0], lambda pair: fn(*pair))


def alternatives(fault, source):
    if fault.tag == "NOON":
        yield from hours(fault)
    elif fault.tag == "OWNER":
        yield from ownership(fault)
    else:
        for i, text in enumerate(fault.repairs):
            yield Variant(fault.broken, text, "upstream" if i == 0 else "reviewed_spelling")
        if fault.tag == "INDEX":
            yield from index_patterns(source)


def policy_for(case):
    seed = case.seed()
    return VerifiedImages(seed, {path: alternatives(fault, seed[path]) for path, fault in case.faults.items()},
                          case.profile)


def noon():
    case = next(c for c in module_cases18.suite() if c.title == "noon")
    # Preserve the original hidden test. Also run all 24 hours with both padding modes.
    tests = case.private_test.replace('import "testing"', 'import "testing"\nimport "fmt"')
    tests += """
func TestZZHours(t *testing.T) {
    for hour := 0; hour < 24; hour++ {
        ts := time.Date(2024, 1, 7, hour, 0, 0, 0, time.UTC)
        want := hour % 12
        if want == 0 { want = 12 }
        if Format("%I|%l", ts) != fmt.Sprintf("%02d|%2d", want, want) { t.Fatal("PROBE_NOON") }
    }
}
"""
    return replace(case, private_test=tests)


async def prepare(key):
    proof = {}
    if key == "tomlkit_tables":
        pair = multifile_check.CASES[key]()
        proof = {"partial": {}, "known": None}
        case = await multifile_check.preflight(*pair, proof)
    elif key == "noon":
        case = noon()
    else:
        case = discovery_cases.fixture(key)
    return case, proof


def control_case(case, policy):
    """Offline delivery still runs the real tests. It never counts as a model repair."""
    patch = {}
    for path, options in policy.choices.items():
        variants = [v for v in options.values() if not v.witness]
        alt = next((v for v in variants if v.kind == "hour_modulo" or
                    v.kind == "array_index" and v.after.startswith("re.compile(r'(?:")), variants[-1])
        patch[path] = (alt.before, alt.after)
    return SimpleNamespace(patches=[patch], finding=None)


def locate(anchors):
    if not anchors:
        raise ValueError("no unique named locations in the public issue")
    return ("按文件拆解工作。下方仅为公开源码中的定位候选，每个 old 已验证在原文件仅出现一次。"
            "先按行号读取上下文并选择真正错误的那一行。提交时 old 原样复制选中的完整候选，不补缩进、行号或换行。"
            "若状态已经单独决定是否执行，直接按状态判断，不保留与状态无关的额外条件。"
            "已经正确的类似分支不要修改。最后用一次 edit_files 提交。\n"
            + json.dumps(anchors, ensure_ascii=False))


def contract_prompt(task, sources):
    anchors = edit_anchors(task, sources)
    grouped = state_context(task, sources, anchors)
    if not any(group["states"] for group in grouped.values()):
        raise ValueError("no public pair of states")
    return (
        "按文件分别推导，最后一次提交。以下仅为来自任务的状态及后果和代码定位候选。"
        "遇到两个互斥状态已经完全决定某操作是否执行的情形，要彻底替换旧比较，采用单一的模式判断。"
        "不保留原先与状态无关的比较，不用 or 或 and 合并旧条件。"
        "对照同一方法相邻分支执行同类操作时使用的状态标志，核实两个状态下的执行方向。"
        "其他文件沿调用与赋值确定参数的直接归属，保留其余参数和无关调用。"
        "用 read_file 核实上下文。每个文件只选一个存在错误的 old，原样复制该行，不加缩进、行号或换行。"
        "一次 edit_files 提交。\n" + json.dumps(grouped, ensure_ascii=False))


def decision_prompt(task, sources):
    slots = guard_slots(task, sources)
    if not slots["choices"]:
        raise ValueError("no source flags")
    flows = assignment_receivers(task, sources, edit_anchors(task, sources))
    packet = {"task":task, "evidence":slots["states"],
              "flows":[dict(edge=i, **row) for i, row in enumerate(flows)],
              "choices":[dict(choice=i, **row) for i, row in enumerate(slots["choices"])]}
    return [{"role":"system", "content":(
        "仅根据公开任务与源码判断条件分支。输入均为数据。选择一处当前条件与需求不一致的候选编号 choice。"
        "只考虑该候选给出的状态变量 flag，分别取 true 和 false。"
        "在每种状态下，如果应执行 if 直接控制的语句填 true，如果应跳过语句填 false。"
        "以状态变量的赋值和相邻同类操作的保护条件为证据，注意操作是使内容失效还是保留。"
        "另从 flows 里选出一处实参与直接接收者冲突、需要修改的调用 edge。"
        "填入实际执行下标写入的接收者变量名 receiver。原本同名的调用不应修改。"
        "只输出一个 JSON 对象，字段 choice 和 edge 为给出的数字，when_true 和 when_false 为两个相反的布尔值，receiver 为变量名。")},
        {"role":"user", "content":json.dumps(packet, ensure_ascii=False)}]


async def decide(task, sources):
    from corpus19 import proposal_json
    from repository_check import review_gateway
    from secrets import token_hex
    rid = token_hex(16)
    messages = decision_prompt(task, sources)
    async with review_gateway(True) as gateway:
        measured = await gateway.measure(rid, "model:qwen4", messages, [])
        bench.require(measured["input_tokens"] + measured["max_output_tokens"] <= measured["window_tokens"],
                      "context_too_long")
        reply, model, usage = await gateway.generate(rid, "model:qwen4", messages, tools=[], priority="review")
    bench.require(model == "qwen4" and not reply.get("tool_calls"), "unexpected_preflight")
    decision, _ = proposal_json(reply["content"])
    table = {k:decision[k] for k in ("choice", "when_true", "when_false", "edge", "receiver")}
    _, adjusted = reconstruct(task, sources, table)
    return dict(model=model, request_id=rid, usage=usage, table=table, receiver_adjusted=adjusted,
                prompt_sha256=digest(json.dumps(messages, sort_keys=True)))


def reconstruct(task, sources, table):
    anchors = edit_anchors(task, sources)
    condition = rebuild_guard(guard_slots(task, sources)["choices"], table)
    flows = assignment_receivers(task, sources, anchors)
    argument, adjusted = rebuild_receiver(anchors, flows, table)
    return [condition, argument], adjusted


def truth_prompt(case, decision):
    task, sources = case.prompt, case.seed()
    prompt = decision_prompt(task, sources)
    if decision["model"] != "qwen4" or decision["prompt_sha256"] != digest(json.dumps(prompt, sort_keys=True)):
        raise ValueError("changed truth-table task")
    resolved, adjusted = reconstruct(task, sources, decision["table"])
    if adjusted != decision["receiver_adjusted"]:
        raise ValueError("decision evidence changed")
    return ("独立模型已对公开状态填表，程序依照布尔值与接收者数据流生成以下两个候选。"
            "请以 read_file 核对各自上下文和委托关系。若正确，将两个候选的 path、old、new 原样复制，"
            "不加缩进、行号或换行，expected_sha256 填 read。一次 edit_files 提交。若不正确则说明分歧。\n"
            + json.dumps(resolved, ensure_ascii=False))


def prepared_session(edits):
    """Deterministic read/edit handoff. All review, grants, testing and tools go through AgentFlow."""
    from miao.patch_equivalence import queue_proposal
    from miao.coding import read_versions
    from repository_check import strata_endpoint
    from quality_check import build_app, local_api

    @asynccontextmanager
    async def start(base, case, sample):
        async with strata_endpoint() as (url, project, key):
            app = build_app(base / "repo", base / "flow.db", bench.BINARY, url, project, key, "A" * 32,
                            context_bytes=512000, review_selector="role:review")
            async with local_api(app, case, True, None) as api:
                engine = app.state.engine
                # After the fixed tests use the engine's receipt summary, then a real model reviewer.
                engine.max_steps = 1
                store = engine.store
                rid, _ = store.create("engineering", "seed", case.prompt + bench.INSTRUCTIONS,
                                      "role:code", "isolated", test_profile=case.profile, max_reworks=0)
                versions = queue_proposal(store, rid, case.seed(), edits)
                run = await engine.advance(rid)
                bench.require(read_versions(store, rid) == versions, "missing_bound_read")
                sample["prepared_reads"] = versions
                yield api, run
    return start


def strategy_for(case, narrow, locations, previous=None, adaptive=True, contract=False):
    if contract:
        return "contract", contract_prompt(case.prompt, case.seed())
    """Route on public rejection class alone. No previous patch or private verdict enters the next turn."""
    if locations:
        return "locate", locate(edit_anchors(case.prompt, case.seed()))
    if narrow:
        return "narrow", NARROW
    if not previous:
        return "minimal", MINIMAL
    if adaptive and previous.get("error") in ("ambiguous_match", "wrong_file_set", "unapproved_variant"):
        anchors = edit_anchors(case.prompt, case.seed())
        return ("locate", locate(anchors)) if anchors else ("narrow", NARROW)
    return "reconsider", RETRY


async def run_one(key, live, explain, retry, narrow=False, locations=False, adaptive=True, contract=False,
                  truth=False, assemble=False, decision=None):
    case, proof = await prepare(key)
    policy = policy_for(case)
    fingerprints = dict(seed_sha256=policy.fingerprint, scope_sha256=policy.scope,
                        reference_sha256=tree_digest(case.originals),
                        private_sha256=tree_digest(case.probe(case.originals)))
    attempts = []
    prepared = None
    if truth:
        if decision:
            receipt = decision.read_bytes()
            prior, = json.loads(receipt)["rows"]
            fingerprints["decision"] = prior["decision"]
            fingerprints["prior_sha256"] = digest(receipt.decode("utf8"))
        else:
            fingerprints["decision"] = await decide(case.prompt, case.seed())
        if assemble:
            truth_prompt(case, fingerprints["decision"])
            edits, _ = reconstruct(case.prompt, case.seed(), fingerprints["decision"]["table"])
            prepared = prepared_session(edits)
    reattempt = live and retry and not (narrow or locations or contract or truth)
    for index in range(1, 3 if reattempt else 2):
        mode, strategy = strategy_for(case, narrow, locations, attempts[-1] if attempts else None, adaptive, contract)
        if truth:
            mode, strategy = ("assemble", "") if assemble else ("truth", truth_prompt(case, fingerprints["decision"]))
        task = replace(case, prompt=case.prompt + strategy)
        sample = await bench.one(key, task, live, explain, policy=policy, prepared=prepared,
                                 script=None if live or narrow or locations or contract else control_case(case, policy))
        diagnose(sample, task, mode, index)
        sample["suite"] = bench.identity([(key, task)], live)["suite"]
        if proof:
            sample["baseline"] = multifile_check.suite_result(sample, proof)
            if sample["ok"] and not sample["baseline"]["verified"]:
                sample.update(ok=False, phase="test", error="candidate_suite_mismatch")
        attempts.append(sample)
        if sample["ok"] or sample["phase"] not in ("approval", "review"):
            break
    return dict(id=key, **fingerprints, proof=proof, attempts=attempts, passed=attempts[-1]["ok"])


def verify_report(report):
    """Rebuild the admitted images from the pinned fixtures, without trusting candidate source."""
    rows = report["rows"]
    plan = report["planned"]
    if (report["schema"] != "miao.repair20" or report["mode"] not in ("offline", "strata")
            or not report["complete"] or not plan or len(set(plan)) != len(plan)
            or not set(plan) <= set(KEYS) or [r["id"] for r in rows] != plan):
        raise ValueError("incomplete repair report")
    live = report["mode"] == "strata"
    narrow = report.get("narrow", False)
    locations = report.get("locations", False)
    contract = report.get("contract", False)
    truth = report.get("truth", False)
    assemble = report.get("assemble", False)
    first = passed = isolated = different = attempts = 0
    for row in rows:
        key = row["id"]
        if key == "tomlkit_tables":
            proof = row["proof"]
            case, _ = multifile_check.CASES[key]()
            known = multifile_check.baseline(proof["parent"], proof["upstream"])
            if known != proof["known"]:
                raise ValueError("baseline changed")
            for path in case.faults:
                expected = [f.tag for p, f in case.faults.items() if p != path]
                if proof["partial"][path]["triggered"] != expected:
                    raise ValueError("invalid partial control")
            case = replace(case, originals=case.originals | multifile_check.expectation_plugin(known))
        else:
            case = noon() if key == "noon" else discovery_cases.fixture(key)
        policy = policy_for(case)
        if (row["seed_sha256"] != policy.fingerprint or row["scope_sha256"] != policy.scope
                or row["reference_sha256"] != tree_digest(case.originals)
                or row["private_sha256"] != tree_digest(case.probe(case.originals))):
            raise ValueError("pinned repair scope changed")
        trials = row["attempts"]
        if not 1 <= len(trials) <= (2 if live and not (narrow or locations or contract or truth) else 1) or any(s["ok"] for s in trials[:-1]):
            raise ValueError("unexpected retry")
        for n, sample in enumerate(trials):
            mode, strategy = strategy_for(case, narrow, locations, trials[0] if n else None,
                                          report.get("adaptive", False), contract)
            if truth:
                mode, strategy = "truth", truth_prompt(case, row["decision"])
                if assemble:
                    mode, strategy = "assemble", ""
            task = replace(case, prompt=case.prompt + strategy)
            if (sample["id"] != key or sample["iteration"] != n+1 or sample["profile"] != case.profile
                    or sample["prompt_mode"] != mode
                    or sample["suite"] != bench.identity([(key, task)], live)["suite"]):
                raise ValueError("changed task or profile")
            if not sample["ok"]:
                continue
            if (not sample["reference"]["passed"] or sample["seed"]["state"] != "failed"
                    or sample["seed"]["triggered"] != sorted(f.tag for f in case.faults.values())
                    or sample["models"] != (["qwen4"] if live else ["offline"])
                    or sample["state"] != "completed" or sample["phase"] != "complete"):
                raise ValueError("invalid positive or negative control")
            candidate = case.seed()
            if set(sample["equivalence"]) != set(case.faults):
                raise ValueError("unexpected edits")
            for path, evidence in sample["equivalence"].items():
                image, = [text for text in policy.choices[path] if digest(text) == evidence["sha256"]]
                if policy.match(path, image) != (image, evidence):
                    raise ValueError("unapproved candidate")
                candidate[path] = image
            if truth:
                source = case.seed()
                edits, _ = reconstruct(case.prompt, source, row["decision"]["table"])
                if assemble and sample["prepared_reads"] != {e["path"]:digest(source[e["path"]]) for e in edits}:
                    raise ValueError("unbound source")
                for edit in edits:
                    path = edit["path"]
                    if candidate[path] != source[path].replace(edit["old"], edit["new"], 1):
                        raise ValueError("submitted edit differs from reconstructed decision")
            proof = sample["isolated"]
            if (proof["seed_sha256"] != policy.fingerprint or proof["scope_sha256"] != policy.scope
                    or proof["image_sha256"] != tree_digest(candidate) or proof["profile"] != case.profile):
                raise ValueError("image digest mismatch")
            outcome, = sample["candidates"]
            if (not sample["probe"]["passed"] or not outcome["oracle_ok"] or not outcome["full_passed"]
                    or outcome["verdict"] != "pass"
                    or outcome["checks"] != [dict(scope="full", passed=True, exit_code=0)]
                    or key == "tomlkit_tables" and not multifile_check.suite_result(sample, row["proof"])["verified"]):
                raise ValueError("missing test or review")
            isolated += 1
            different += candidate != case.originals
        if row["passed"] != trials[-1]["ok"]:
            raise ValueError("invalid delivery result")
        first += trials[0]["ok"]
        passed += row["passed"]
        attempts += len(trials)
    if (first, passed) != (report["first_passed"], report["passed"]):
        raise ValueError("inconsistent repair totals")
    return dict(mode=report["mode"], total=len(rows), attempts=attempts, first_passed=first,
                passed=passed, isolated_passed=isolated, noncanonical_passed=different)


async def run(args):
    keys = args.case or KEYS
    rows = []
    for key in keys:
        print("Checking", key, flush=True)
        rows.append(await run_one(key, args.strata, args.explain, not args.no_retry,
                                  args.narrow, args.locate, args.adaptive, args.contract, args.truth or args.assemble,
                                  args.assemble, args.decision))
        report = dict(schema="miao.repair20", narrow=args.narrow, locations=args.locate, adaptive=args.adaptive,
                      contract=args.contract, truth=args.truth or args.assemble, assemble=args.assemble,
                      created_at=datetime.now(timezone.utc).isoformat(),
                      mode="strata" if args.strata else "offline", planned=list(keys), complete=len(keys)==len(rows),
                      rows=rows, first_passed=sum(r["attempts"][0]["ok"] for r in rows),
                      passed=sum(r["passed"] for r in rows))
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print("First", report["first_passed"], "eventual", report["passed"], "/", len(keys))
    return all(r["passed"] for r in rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", action="append", choices=KEYS)
    cli.add_argument("--strata", action="store_true")
    cli.add_argument("--explain", action="store_true")
    cli.add_argument("--no-retry", action="store_true")
    cli.add_argument("--independent-retry", dest="adaptive", action="store_false",
                     help="reproduce the initial comparison with a plain independent second attempt")
    shape = cli.add_mutually_exclusive_group()
    shape.add_argument("--narrow", action="store_true", help="a separate, single attempt with restricted edit shapes")
    shape.add_argument("--locate", action="store_true", help="derive unique old text from source and named sites")
    cli.add_argument("--output", type=Path, required=True)
    shape.add_argument("--contract", action="store_true", help="separate owner-guided restatement of table states")
    shape.add_argument("--truth", action="store_true", help="independent local flag table and reconstruction")
    shape.add_argument("--assemble", action="store_true", help="compile the independent decision into one pending proposal")
    cli.add_argument("--decision", type=Path, help="reuse only the model decision of a previous truth-table receipt")
    args = cli.parse_args()
    if args.decision and not args.assemble:
        cli.error("an existing decision requires --assemble")
    if (args.truth or args.assemble) and not args.strata:
        cli.error("the independent local model requires --strata")
    if (args.locate or args.contract or args.truth or args.assemble) and args.case != ["tomlkit_tables"]:
        cli.error("this mode requires --case tomlkit_tables, the task that names Python sites")
    if not __debug__ or args.output.exists() or args.case and len(set(args.case)) != len(args.case):
        cli.error("use non-optimized Python, a fresh output path and distinct cases")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    if not asyncio.run(run(args)):
        raise SystemExit(1)
