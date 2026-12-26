"""Offline replay of synthetic receipts. Does not import candidates, open a credential store or access the network."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import greenfield_b3 as g


def require(ok, message):
    if not ok:
        raise ValueError(message)


def score(report):
    trials=report["attempts"]
    require(len(trials)==report["used"]<=report["budget"] and len(trials)>=2, "invalid budget")
    base,trial=trials[:2]
    require((base["kind"],trial["kind"])==("base","candidate") and
            base["sha256"]==report["base"] and trial["sha256"]==report["candidate"], "wrong source")
    best, passed, seen = None, set(), set()
    expected = {row["name"] for row in base["checks"]}
    require(len(expected)==11 and "tk_widget_smoke" in expected,"missing check")
    changed=sorted(n for n in g.FILES if base["files"][n]!=trial["files"][n])
    require(changed==report["changed"], "changed files")
    for attempt in trials:
        restored=set(attempt["rolled_back"])
        require(restored<=set(changed), "invalid rollback")
        files = {p:(base if p in restored else trial)["files"][p] for p in g.FILES}
        digest=g.digest(g.encode(files))
        require(files==attempt["files"] and digest==attempt["sha256"] and digest not in seen,"image mismatch")
        seen.add(digest)
        rows=attempt["checks"]
        require(len(rows)==len(expected) and {r["name"] for r in rows}==expected and
                all(type(r["passed"]) is bool for r in rows),"changed check set")
        ok={r["name"] for r in rows if r["passed"]}
        improved = best is None or ok > passed
        require(attempt["retained"] is improved and attempt["passed"]==len(ok)
                and attempt["regressions"]==sorted(passed-ok), "incorrect gate")
        if improved:
            best,passed=attempt,ok
    require(best["sha256"]==report["selected"] and len(passed)==report["passed"]
            and report["rollbacks"]==best["rolled_back"],"unverified selection")
    return {"scores":[r["passed"] for r in trials],"selected":report["passed"],
            "rollback":report["rollbacks"],"used":len(trials)}


def check(root):
    root = root.resolve(strict=True)
    evidence={}
    def read(name):
        raw=(root/(name+".json")).read_bytes()
        evidence[name+".json"]=sha256(raw).hexdigest()
        return json.loads(raw)
    vault=read("variable")
    require(vault["passed"] and vault["scope"]=="project" and vault["intercepted"]
            and vault["approved"] and vault["dispatched"]==["variable_request"]
            and vault["preflights"]>=1 and vault["generations"]>=2 and vault["cited"]
            and vault["plaintext_absent"],"variable check incomplete")
    lib=read("library")
    require(lib["passed"] and lib["model"]=="qwen4" and lib["mode"]=="strata" and
            lib["synthetic"] and lib["masked"] and lib["readonly"] and lib["owner_required"]
            and lib["new_runs"]==0 and lib["memory_saved_and_removed"],"library check incomplete")
    research=read("research")
    require(research["spent"]==sum(c["units"] for c in research["calls"])<=research["budget"] and
            all(c["status"]=="ok" for c in research["calls"]) and
            [c["tool"] for c in research["calls"]]==["batch_search","extract","extract"] and
            len({p["host"] for p in research["pages"]})==2 and research["comparison"]["status"]=="multiple_text_matches"
            and sorted(research["comparison"]["sources"])==sorted(p["url"] for p in research["pages"]),
            "unexpected research evidence")
    media=read("media")
    success,cancel=media["jobs"]
    require(media["passed"] and media["deduplicated"] and cancel["state"]=="cancelled" and
            success["state"]=="completed" and success["progress"]==100 and
            success["input"]==media["input"]["id"]==media["output"]["sources"][0]["input"]
            and success["output"]==media["output"]["id"] and
            g.digest((root/"waveform.png").read_bytes())==media["output"]["sha256"],"broken media chain")
    stages=read("team")["stages"]
    require([(s["stage"],s["model"]) for s in stages]==[(k,m) for k,_,m in g.STAGES]
            and len(set(s["request"] for s in stages))==len(stages)
            and all(s["via_proxy"]==(s["model"]!="qwen4") for s in stages),"unexpected roles or proxy")
    reports={k:read("guard-"+k) for k in ("history","new","retry")}
    require(reports["new"]["base"]==reports["retry"]["base"]==read("team")["source_bundle"],"baseline drift")
    return dict(schema="miao.beta4.assessment",models=[s["model"] for s in stages],
                guards={k:score(r) for k,r in reports.items()},evidence=evidence)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder",type=Path,required=True)
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    report=check(args.folder)
    args.output.write_bytes(g.encode(report))
    print("PASS", len(report["evidence"]), "receipts and waveform")
