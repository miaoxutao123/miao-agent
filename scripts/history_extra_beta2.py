"""Two previously exercised Python history pairs, reported separately from unseen tasks."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from repository_cases import CASES, LICENSES
from repository_check import check_fixture, review_gateway
import engineering_check as bench
from miao import source_patch
from miao.patch_equivalence import Variant, VerifiedImages, digest, tree_digest

TASKS = {
    "pointer_join": "用自定义 JSON 指针子类拼接路径时会丢失子类。无论通过方法还是除号拼接，"
                    "结果都应保留左侧指针的具体类型，即使右侧是另一种子类也一样。请保留转义与原有异常处理。",
    "parse_clock": "解析带小数秒的 ISO 时间戳时，微秒数偶尔会少一。位数不足时要从右侧补零，"
                   "多出的位数直接截断，避免舍入，同时保持其余日期、时区和时间解析行为。",
}
SCHEMA = "miao.history.extra.beta2"
MANIFEST = "1bc63e206e2e3bbb9bc87577bd3b9ddeb97ca4ce690ff30769116ca51c2b7b55"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def cohort():
    cases, records = {}, {}
    for key, task in TASKS.items():
        case = CASES[key]()
        case.prompt = task
        path, = case.faults
        fault = case.faults[path]
        tree = case.seed()
        files = {p: text for p, text in tree.items()
                 if source_patch.implementation(p) and p != "tests.py"}
        variants = [Variant(fault.broken, approved, "reviewed_history") for approved in fault.repairs]
        policy = VerifiedImages(tree, {path: variants}, case.profile)
        require(policy.match(path, case.control_tree()[path])[0] is None, "negative fixture inside scope")
        require(variants[0].image(tree[path]) == case.originals[path], "reference mismatch")
        cases[key] = case, files, policy, variants
        records[key] = dict(repo=case.repo, license=LICENSES[case.repo][0],
                            parent=case.parent.commit, fix=case.fix.commit, profile=case.profile,
                            task_sha256=digest(task), sources_sha256=tree_digest(files),
                            seed_sha256=policy.fingerprint, scope_sha256=policy.scope,
                            reference_sha256=digest(case.originals[path]),
                            tests_sha256=tree_digest(case.probe(tree)), control_sha256=digest(case.control_tree()[path]))
    require(digest(json.dumps(records, sort_keys=True)) == MANIFEST, "history cohort drift")
    return cases, records, MANIFEST


def bind(fixture, edits):
    """A model edit can select a pre-reviewed fixture. It never enters the executable tree."""
    case, files, policy, variants = fixture
    path, = case.faults
    if not edits:
        return None, "invalid_draft"
    if len(edits) != 1 or edits[0]["path"] != path:
        return None, "wrong_file_set"
    old, new, line = (edits[0][k] for k in ("old", "new", "line"))
    source = files[path]
    if source.count(old) != 1 or line != 1 + source.count("\n", 0, source.index(old)):
        return None, "unbound_draft"
    trusted, evidence = policy.match(path, source.replace(old, new, 1))
    if trusted is None:
        return None, "outside_scope"
    index = next(i for i, v in enumerate(variants) if v.image(source) == trusted)
    return index, evidence["sha256"]


def compact(result):
    return {k: v for k, v in result.items() if k != "elapsed_ms"}


async def exercise(key, fixture, index):
    case, files, policy, variants = fixture
    path, = case.faults
    fault = case.faults[path]
    negative = await check_fixture(case, case.control_tree(), True)
    require(negative["state"] == "failed" and negative["triggered"] == [fault.tag],
            "negative control lost its failure signature")
    variant = variants[index]
    scripted = SimpleNamespace(patches=[{path: (variant.before, variant.after)}], finding=None)
    trial = await bench.one(key, case, False, policy=policy, script=scripted)
    if not trial["ok"]:
        raise RuntimeError((key, trial["phase"], trial.get("error")))
    expected_tree = case.seed() | {path: variant.image(files[path])}
    require(trial["isolated"]["image_sha256"] == tree_digest(expected_tree), "isolated tree changed")
    require(trial["project_tests"]["collected"] > 0, "missing full-suite counts")
    return dict(negative=compact(negative), seed=compact(trial["seed"]), reference=compact(trial["reference"]),
                candidate=compact(trial["probe"]), project_tests=trial["project_tests"], isolated=trial["isolated"])


def draft_path(output, key):
    return output.with_suffix(".drafts") / (key + ".json")


async def draft(gateway, fixture, artifact):
    case, files, _, _ = fixture
    trace = dict(sources_sha256=tree_digest(files), task_sha256=digest(case.prompt))
    try:
        edits = await source_patch.propose(gateway, case.prompt, files, trace)
    except (ValueError, TypeError, KeyError, IndexError, SyntaxError, RecursionError):
        if not trace.get("calls"):
            raise
        edits = None
    raw = json.dumps(edits, ensure_ascii=False, indent=2).encode()
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(raw)
    trace["draft_sha256"] = sha256(raw).hexdigest()
    return edits, trace


async def sample(key, fixture, edits, trace):
    case, _, _, _ = fixture
    if trace is None:
        index = 0
        reason = digest(case.originals[next(iter(case.faults))])
    else:
        index, reason = bind(fixture, edits)
    row = dict(id=key, trace=trace, ok=index is not None, variant=index)
    if index is None:
        return row | dict(error=reason)
    evidence = await exercise(key, fixture, index)
    return row | dict(image_sha256=reason, tests=evidence)


async def run(output, live):
    cases, records, manifest = cohort()
    report = dict(schema=SCHEMA, mode="strata" if live else "offline", cohort="historical_regression",
                  manifest=manifest, records=records, planned=list(cases), samples=[], passed=0, complete=False)
    async with review_gateway(live) as gateway:
        for key, fixture in cases.items():
            proposal = await draft(gateway, fixture, draft_path(output, key)) if live else (None, None)
            row = await sample(key, fixture, *proposal)
            report["samples"].append(row)
            report["passed"] += int(row["ok"])
            report["complete"] = len(cases) == len(report["samples"])
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
            print(key, row.get("error", "pass"), flush=True)
    return report


def recover(fixture, trace, artifact):
    case, files, _, _ = fixture
    raw = artifact.read_bytes()
    require(sha256(raw).hexdigest() == trace["draft_sha256"] and
            trace["task_sha256"] == digest(case.prompt) and trace["sources_sha256"] == tree_digest(files),
            "changed proposal or source")
    edits = json.loads(raw)
    calls = trace["calls"]
    sites = source_patch.symbols(files)
    messages = [source_patch.outline(case.prompt, sites)]
    stages = [c["stage"] for c in calls]
    require(stages in (["locate"], ["locate", "draft"]), "unexpected inference stages")
    if len(calls) == 2:
        chosen = [loc["id"] for loc in trace["locations"]]
        views = source_patch.windows(sites, chosen, files, case.prompt)
        messages.append(source_patch.draft_request(case.prompt, views, policy=trace.get("draft_policy", 1))[0])
    for prompt, call in zip(messages, calls, strict=True):
        require(call["model"] == "qwen4" and digest(json.dumps(prompt, sort_keys=True)) == call["prompt_sha256"],
                "prompt mismatch")
    if edits is not None:
        images = {e["path"]: digest(files[e["path"]].replace(e["old"], e["new"], 1)) for e in edits}
        require(images == trace["images"] and len(calls) == 2, "proposal image mismatch")
    return edits


async def verify(path):
    report = json.loads(path.read_bytes())
    cases, records, manifest = cohort()
    require(report["manifest"] == manifest and report["records"] == records and report["complete"] and
            report["schema"] == SCHEMA and report["mode"] in ("strata", "offline") and
            report["cohort"] == "historical_regression" and
            report["planned"] == list(cases) == [r["id"] for r in report["samples"]], "invalid cohort")
    for row in report["samples"]:
        key = row["id"]
        trace = row["trace"]
        require((trace is not None) == (report["mode"] == "strata"), "mode mismatch")
        edits = recover(cases[key], trace, draft_path(path, key)) if trace is not None else None
        expected = await sample(key, cases[key], edits, trace)
        require(expected == row, key + ": evidence changed")
        print(key, "recomputed", flush=True)
    require(sum(s["ok"] for s in report["samples"]) == report["passed"], "score mismatch")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--strata", action="store_true")
    mode.add_argument("--verify", type=Path)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if not __debug__ or bool(args.output) == bool(args.verify):
        cli.error("use --output for a new run, or --verify with non-optimized Python")
    if args.verify:
        report = asyncio.run(verify(args.verify))
    else:
        if args.output.exists() or args.output.with_suffix(".drafts").exists():
            cli.error("use a fresh receipt and draft directory")
        args.output.parent.mkdir(exist_ok=True, parents=True)
        report = asyncio.run(run(args.output, args.strata))
    print(report["mode"], report["passed"], "/", len(report["planned"]), report["manifest"])


if __name__ == "__main__":
    main()
