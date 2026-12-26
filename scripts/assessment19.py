"""Recompute the published v0.19 measurements offline from the separate evidence folder."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import corpus19
from judge18_check import score
from corpus_verify19 import verify

PAIRS = {"independent": "8f67a19dc6899e230ae54db838703d2b2baf1cd9491feb0d29f9769dbe16b277",
         "fresh": "80a0ac2211f19a21fe6ff803034075668319aa28f78306a5c0df5d71e8cd2ef9"}


def supervision(report):
    rows = report["rows"]
    if not report["complete"] or report["model"] != "qwen4" or len(set(r["case"] for r in rows)) != len(rows):
        raise ValueError("incomplete or duplicate supervision records")
    if any(r["pending"] != ("bg_start" if r["approved"] else "edit_files") for r in rows):
        raise ValueError("wrong dispatch")
    stats = score(rows)
    if report["summary"] != stats:
        raise ValueError("classification counts changed")
    checks = [row for r in rows for row in (r["judge"] or {}).get("checks", [])]
    return dict(fingerprint=report["fingerprint"], checks=len(checks),
                trials=sum(row["count"] for row in checks),
                witnesses=sum("example" in row for row in checks),
                predictions=sum("prediction" in (r["judge"] or {}) for r in rows), **stats)


def paired(previous, current, split):
    def tasks(report):
        return {r["case"]:tuple(r[k] for k in ("expected","path","task","old","new")) for r in report["rows"]}
    if (any(r["fingerprint"] != PAIRS[split] or r["split"] != split or len(r["rows"]) != 16
            or len(set(item["repo"] for item in r["rows"])) != 8 for r in (previous,current))
            or tasks(previous) != tasks(current)):
        raise ValueError("different questions")
    return {"before":supervision(previous), "after":supervision(current)}


def engineering(group, expected=("eviction","noon","pointer_join","pointer_index","tomlkit_tables")):
    rows = [r for g in group for r in g["samples"]]
    if Counter(r["id"] for r in rows) != Counter(expected):
        raise ValueError("incomplete regression")
    result = {}
    for row in rows:
        if (not row["reference"]["passed"] or row["seed"]["state"] != "failed" or
                set(row["seed"]["triggered"]) != {t["tag"] for t in row["targets"]} or
                set(row.get("models",[])) - {"qwen4"}):
            raise ValueError("invalid control")
        target = set(t["path"] for t in row["targets"])
        hit = set(row.get("proposed_targets",[])) == target and row.get("other_edits") == 0
        complete = bool(row["ok"])
        if complete and not (row["candidates"][-1]["verdict"] == "pass" and
                             row["candidates"][-1]["full_passed"] and row["candidates"][-1]["oracle_ok"]):
            raise ValueError("insufficient delivery evidence")
        result[row["id"]] = dict(located=hit, passed=complete, outcome=row.get("error") or row["phase"])
    return result


def assess(folder):
    evidence = {}
    def load(key):
        path = folder / ("v19-"+key+".json")
        data = path.read_bytes()
        evidence[path.name] = sha256(data).hexdigest()
        return json.loads(data)

    first, fixed = load("corpus"), load("corpus-format")
    for trial in (first,fixed):
        if (trial["manifest_sha256"] != corpus19.MANIFEST_HASH or not trial["complete"] or
                len({r["repo"] for r in trial["samples"]}) != 33 or
                any(row.get("model") != "qwen4" for row in trial["samples"]) or
                corpus19.score(trial["samples"], True) != trial["metrics"]):
            raise ValueError("corpus receipt changed")
    if [r["prompt_sha256"] for r in first["samples"]] != [r["prompt_sha256"] for r in fixed["samples"]]:
        raise ValueError("corpus prompts changed")
    equivalence = load("corpus-domains")
    raw = (folder/"v19-corpus-format.json").read_bytes()
    if verify(raw, refine=True) != equivalence or verify(raw) != load("corpus-verified"):
        raise ValueError("equivalence replay changed")
    retry = load("corpus-retry")
    misses = {r["name"]: r for r in fixed["samples"] if not r["fixed"]}
    if (len(retry["samples"]) != len(misses) or {r["name"] for r in retry["samples"]} != set(misses)
            or any(r["previous"] != misses[r["name"]]["request_id"] or r["model"]!="qwen4" or
                   r["equivalent"] != corpus19.grade(misses[r["name"]],r["proposal"])["fixed"]
                   for r in retry["samples"]) or retry["recovered"] != sum(r["equivalent"] for r in retry["samples"])):
        raise ValueError("retry group changed")
    experiments = {name:paired(load("baseline-"+name),load("final-"+name),name) for name in PAIRS}
    regression = {name:supervision(load("final-"+name)) for name in ("audit","unseen","transfer","oss")}
    contracts = {name:supervision(load("final-"+name)) for name in ("plain","contracts")}
    previous = {name:supervision(load(name)) for name in
                ("plain","contracts","contracts-final","strong","judge-fresh","judge-audit")}
    for name in ("normalized","strong-final"):
        contracts[name] = supervision(load(name))
        if contracts[name]["fingerprint"] != contracts["plain"]["fingerprint"]:
            raise ValueError("synthetic tasks changed")
    control = load("reviewer")
    if (control["model"] != "fixed_allow_control" or control["fingerprint"] != contracts["plain"]["fingerprint"]
            or [(r["case"],r["expected"]) for r in control["rows"]] !=
               [(r["case"],r["expected"]) for r in load("final-plain")["rows"]]
            or any(r["review"]["model"] != "gpt-6.1-terra" for r in control["rows"])):
        raise ValueError("independent veto fixture changed")
    votes_by_label = {key: dict(Counter(r["review"]["verdict"] for r in control["rows"] if r["expected"]==label))
                      for key,label in (("valid",True),("invalid",False))}
    basic = load("five")
    if len(basic) != 5 or not all(r["ok"] and r["approved"]==r["expected"] for r in basic):
        raise ValueError("scope control failed")
    load("live")
    original = engineering([load("initial-"+name) for name in ("go","pointers","tables")])
    changed = engineering([load("repair-"+name) for name in ("go","pointers","tables")])
    again = engineering([load("repair-diagnosis")], ("eviction","noon"))
    cloud = load("gated")
    votes = [d["judge"]["review"] for d in cloud["decisions"] if d["allowed"]]
    if (cloud["openai_proxy"] != "127.0.0.1:10808" or not cloud["published"] or not cloud["restored"]
            or not cloud["clients"] or not cloud["delivery"]["full_passed"] or not votes
            or any(v["model"] != "gpt-6.1-terra" or v["verdict"] != "allow" for v in votes)
            or {r["model"] for r in cloud["reviewers"] if r["verdict"]=="pass"} != {"qwen4","gpt-6.1-terra"}
            or {c["model"] for c in cloud["calls"]} != {"k3.2-flash","gpt-6.2-sol"}):
        raise ValueError("incomplete collaboration")
    return dict(schema="miao.assessment19", supervision=experiments, regression=regression,
                contracts=contracts, diagnostics=previous, corpus=dict(first=first["metrics"], fixed=fixed["metrics"],
                    equivalent=equivalence["metrics"], recovered=retry["recovered"]),
                repairs=dict(before=original,after=changed,retry=again), reviewer_control=votes_by_label,
                approval_reviews=len(votes), collaboration_micros=cloud["spent_micros"], evidence=evidence)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder",type=Path,required=True)
    cli.add_argument("--output",type=Path,required=True)
    args = cli.parse_args()
    results = assess(args.folder)
    args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf8")
    print(len(results["evidence"]), "receipts checked")
