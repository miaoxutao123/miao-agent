"""Offline, post-hoc checks for two fixed TOML proposals. Never revise the first-pass score."""
import argparse
import asyncio
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
from types import SimpleNamespace

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_KIMI_KEY", "MIAO_OFFLINE_CACHE",
                "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        os.environ.pop(key, None)

from history20_check import CASES, MANIFEST, historical, bench
from miao.patch_equivalence import Variant, VerifiedImages, digest

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
PATH = "toml/decoder.py"
IMAGES = {"quoted": "4d42b4241570d8267195186225e0182020a2729fd44ff3fbb6f5ea21d6109de8",
          "boolean": "10752043bffa6beaa3ed0c321c37e1e422ff91669863d8c2308c4b4591a962df"}
# Trusted handwritten constants only. The local JSON is input to comparisons, never to execution.
QUOTED = "                    while len(groupstr) < 2 or not groupstr[0] == groupstr[-1]:"
BOOLEAN = """        if v == 'true':
            return (True, "bool")
        elif v == 'false':
            return (False, "bool")
        elif v.lower() == 'true':
            raise ValueError("Only all lowercase booleans allowed")
        elif v.lower() == 'false':
            raise ValueError("Only all lowercase booleans allowed")"""
ERROR = "ValueError: Only all lowercase booleans allowed"


def boolean_oracle(v):
    if v == "true":
        return True
    if v.lower() == "true":
        return ERROR
    if v == "false":
        return False
    if v.lower() == "false":
        return ERROR
    return "fallthrough"


def boolean_branch(v):
    if v == "true":
        return True
    if v == "false":
        return False
    if v.lower() in ("true", "false"):
        return ERROR
    return "fallthrough"


def alternatives(key, before):
    if key == "quoted":
        # The guard requires a leading quote. Joining later segments preserves it.
        domain = [q + "".join(cs) for q in "\"'" for n in range(5)
                  for cs in product("\"'.x ", repeat=n)]
        def oracle(s):
            return s[0] != s[-1] or len(s) == 1
        candidate = Variant.compare(before, QUOTED, key, domain, oracle,
                                    lambda s: len(s) < 2 or not s[0] == s[-1])
        wrong = Variant.compare(before, QUOTED.replace("< 2", "<= 2"), key, domain, oracle,
                                lambda s: len(s) <= 2 or not s[0] == s[-1])
    else:
        domain = ["".join(chars) for word in ("true", "false")
                  for chars in product(*[(c, c.upper()) for c in word])]
        domain += ["0", "1", "True ", " false", "'true'", "FALSE.", "false0", "truth", "真", "[]"]
        candidate = Variant.compare(before, BOOLEAN, key, domain, boolean_oracle, boolean_branch)
        wrong = Variant.compare(before, BOOLEAN.replace("elif v.lower() == 'false':",
                                                       "elif v == 'FALSE':"),
                                key, domain, boolean_oracle,
                                lambda s: "fallthrough" if s.lower() == "false"
                                and s not in ("false", "FALSE") else boolean_branch(s))
    return candidate, wrong


async def adjudicate(row, artifact):
    key = row["id"]
    case = historical(key)
    before = case.faults[PATH].broken
    source = case.seed()[PATH]
    variant, wrong = alternatives(key, before)
    trusted = variant.image(source)
    line = source[:source.index(before)].count("\n") + 1
    trace = row["trace"]
    raw = artifact.read_bytes()
    assert not row["ok"] and row["error"] == "unapproved_variant"
    assert digest(CASES[key][1]) == trace["task_sha256"]
    assert sha256(raw).hexdigest() == trace["draft_sha256"]
    assert json.loads(raw) == [dict(path=PATH, line=line, old=before + "\n", new=variant.after + "\n")]
    assert trace["images"] == row["rejected_images"] == {PATH: IMAGES[key]}
    assert digest(trusted) == IMAGES[key]
    assert variant.witness is None and wrong.witness
    policy = VerifiedImages(case.seed(), {PATH: [variant, wrong]}, case.profile)
    assert policy.match(PATH, trusted)[0] == trusted
    rejected, evidence = policy.match(PATH, wrong.image(source))
    assert rejected is None and evidence["example"] == wrong.witness
    assert policy.match(PATH, trusted + "\n")[0] is None
    # The boolean task requires separate guards directly following the matching branches.
    shape_ok = key == "quoted" or variant.after.index("elif v.lower() == 'true'") < \
        variant.after.index("elif v == 'false'")
    script = SimpleNamespace(patches=[{PATH: (before, variant.after)}], finding=None)
    trial = await bench.one(key, case, False, policy=policy, script=script)
    if not trial["ok"]:
        raise RuntimeError((key, trial["phase"], trial.get("error")))
    summary = {k: trial[k] for k in ("reference", "seed", "probe", "project_tests", "isolated")}
    assert summary["seed"]["triggered"] == [key.upper()]
    assert summary["reference"]["passed"] and summary["probe"]["passed"]
    assert summary["project_tests"]["collected"] > 0 and not summary["project_tests"]["failed"]
    return dict(id=key, original_ok=False, draft_sha256=trace["draft_sha256"],
                base_sha256=digest(source), image_sha256=digest(trusted), full_image_match=True,
                domain_cases=variant.count, counterexample_control=wrong.witness,
                extra_byte_rejected=True, shape_ok=shape_ok, behavior_passed=True,
                disposition="posthoc_supported" if shape_ok else "rejected_branch_order",
                trial=summary)


async def run():
    receipt = ROOT / "beta-focused.json"
    raw = receipt.read_bytes()
    original = json.loads(raw)
    assert original["manifest"] == MANIFEST and original["complete"] and not original.get("prior")
    results = []
    for key in IMAGES:
        row, = (r for r in original["samples"] if r["id"] == key)
        artifact = receipt.with_suffix(".drafts") / (key + ".json")
        result = await adjudicate(row, artifact)
        print(key, result["disposition"], result["domain_cases"], flush=True)
        results.append(result)
    assert receipt.read_bytes() == raw
    return dict(schema="miao.beta.adjudicated", mode="offline_posthoc", manifest=MANIFEST,
                original_sha256=sha256(raw).hexdigest(), first_pass=original["passed"],
                planned=len(original["planned"]), score_changed=False, results=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=ROOT / "beta-adjudicated.json")
    args = cli.parse_args()
    if not __debug__ or args.output.exists():
        cli.error("Use a fresh report path and non-optimized Python")
    report = asyncio.run(run())
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
