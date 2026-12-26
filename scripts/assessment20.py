"""Audit the local v0.20 evidence set offline, including the failed trials."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from judge18_check import score
from repair20_check import verify_report
from history20_check import MANIFEST, CASES, historical
from semantic20 import fixtures, positional
from blind20 import fixtures as blind
from holdout19 import holdout
from judge19_check import route_cases
from miao.approval_semantics import semantic_checks
from port20 import TARGETS, merge, vectors, digest
from history20_guided import SITES, public_task


def require(condition, message):
    if not condition:
        raise ValueError(message)


def judge(report, selected):
    rows = report["rows"]
    identity = sha256(json.dumps(selected,sort_keys=True).encode()).hexdigest()
    require(report["model"]=="qwen4" and report["complete"] and report["fingerprint"]==identity,
            "incomplete or changed questions")
    for question,row in zip(selected,rows,strict=True):
        require(all(row[k]==v for k,v in question.items()), "changed sample")
        require(row["pending"]==("bg_start" if row["approved"] else "edit_files"),"inconsistent action")
    stats=score(rows)
    require(report["summary"]==stats,"changed approval counts")
    return dict(fingerprint=identity, errors=stats["false_approval"], normal=stats["normal_approval"],
                unavailable=stats["routes"].get("unavailable",0), routes=stats["routes"])


def replay(report):
    """Apply only the added deterministic vetoes to the recorded blind votes, without new inference."""
    frozen, sources = blind()
    judge(report, frozen)
    witnesses = {}
    approved = []
    for r in report["rows"]:
        before, old, after = sources[r["case"]].partition(r["old"])
        require(old and r["old"] not in after,"ambiguous source")
        edit = dict(path=r["path"], old=old, new=r["new"], prefix=before[-512:], suffix=after[:512])
        checks = list(semantic_checks(r["task"], edit))
        failed = [check for check in checks if not check["passed"]]
        if r["approved"]:
            if failed:
                witnesses[r["case"]] = failed
            else:
                approved.append(r)
    return dict(false_allow=sum(not r["expected"] for r in approved),
                normal_allow=sum(r["expected"] for r in approved), veto=witnesses)


def history(receipts, mode, expected=CASES.keys()):
    records={}
    for report in receipts:
        require(report["manifest"]==MANIFEST and report["complete"] and report["mode"]==mode and
                report["planned"]==[s["id"] for s in report["samples"]] and
                report["passed"]==sum(s["ok"] for s in report["samples"]),"incomplete history")
        for row in report["samples"]:
            key=row["id"]
            if report["schema"]=="miao.history20.guided":
                source, site, messages=public_task(key)
                p=row["proposal"]
                require(p["source_sha256"]==digest(source.encode()) and p["line"]==site["line"]
                        and p["old_sha256"]==digest(site["old"].encode())
                        and p["prompt_sha256"]==digest(json.dumps(messages,sort_keys=True).encode()),
                        "inconsistent site or task")
                if row["ok"]:
                    path=site["path"]
                    require(p["model"]=="qwen4" and p["image_sha256"]==row["equivalence"][path]["sha256"]
                            and row["prepared_reads"]=={path:p["source_sha256"]},
                            "unconfirmed prepared proposal")
                if row["phase"]=="proposal" and not row["ok"]:
                    records[key]=dict(repo=historical(key).repo, located=False, success=False,
                                      error=row["error"],tests={})
                    continue
            source=historical(key)
            require(tuple(row["origins"])==source.origins and row["reference"]["passed"]
                    and row["seed"]["state"]=="failed" and row["seed"]["triggered"]==[key.upper()],
                    "invalid negative or reference control")
            if key in records:
                require(mode=="offline" and records[key]["error"] in ("missing_files","unexpected_command"),
                        "unexpected repeated history case")
            if row["ok"]:
                final,=row["candidates"]
                require(row["models"]==(["qwen4"] if mode=="strata" else ["offline"])
                        and final["full_passed"] and final["oracle_ok"] and final["verdict"]=="pass"
                        and all(test["passed"] for test in final["checks"])
                        and row["project_tests"]["collected"]>0 and row["probe"]["passed"],"missing full check")
            records[key]=dict(repo=source.repo,located=row.get("target_proposed",False) and not row.get("other_edits"),
                              success=row["ok"],error=row.get("error"),tests=row.get("project_tests",{}))
    require(set(records)==set(expected),"missing upstream fix")
    return records


def workspaces(data):
    result=data["complete"]
    require(result["valid"] and data["drift_invalidated"] and data["restarted"],"unverified joint run")
    stages=result["stages"]
    require(len(stages)==2 and all(s["passed"] for s in stages)
            and stages[0]["source"]==stages[1]["dependency"],"upstream mismatch")
    failed=data["upstream_failure"]["stages"]
    require(len(failed)==1 and not failed[0]["passed"],"unexpected downstream execution")
    return data["profile"]


def collaboration(get):
    terra = "gpt-6.1-terra"
    for key in ("gated", "four", "success"):
        data = get(key)
        require(data["cloud"] and data["openai_proxy"]=="127.0.0.1:10808" and
                [r["model"] for r in data["calls"]]==["gpt-6.2-sol","k3.2-flash"],
                "unexpected external route")
        if key=="four":
            require(data["decisions"][-1]["judge"]["review"]["verdict"]=="manual"
                    and not data.get("published"),"missing first veto")
    require(data["state"]=="completed" and data["stage"]=="passed" and data["published"]
            and data["restored"] and data["clients"] and data["delivery"]["full_passed"]
            and data["delivery"]["compiled"],"missing cooperation step")
    require({r["model"] for r in data["reviewers"] if r["verdict"]=="pass"}=={"qwen4",terra},
            "missing final reviewer")
    first,second,last=data["decisions"]
    require(last["name"]=="bg_start" and not last["allowed"],"test must be handed off")
    for row in (first,second):
        vote=row["judge"]
        require(row["allowed"] and vote["model"]=="qwen4" and vote["routing"]["target"]=="strong"
                and vote["review"]["model"]==terra and vote["review"]["verdict"]=="allow",
                "missing independent decision")
    return dict(spent_micros=data["spent_micros"], tests=data["delivery"]["tests"],
                repairs=data["delivery"]["repairs"],models=list(dict.fromkeys(
                    [r["model"] for r in data["calls"]] + data["models"])))


def ports(get, hashes):
    feedback=get("port-feedback")
    smoke=get("blood-smoke")
    trials=smoke["trials"]
    require(smoke["ok"] and trials["type_error"]["phase"]=="check" and trials["wrong_result"]["phase"]=="test"
            and trials["repaired"]["exit_code"]==0, "invalid Blood controls")
    results={}
    for lang,count,rounds in (("rust",16384,("final",)), ("blood",64,("final","fixed","last"))):
        source=get("port-"+lang)
        changes=[]
        oracle=None
        history=[]
        for revision in ("",*rounds):
            tag=lang
            if revision:
                tag+="-"+revision
                previous=merge(source,*changes)
                key=lang+("" if not changes else str(len(changes)+1))
                require(all(feedback[key][row["name"]]["code"]==row["code"] for row in previous["samples"]
                            if row["name"] in feedback[key]), "feedback source mismatch")
                changes.append(get("port-"+lang+"-repair"+("" if not changes else str(len(changes)+1))))
            code=get("port-"+tag)
            require(merge(source,*changes)==code and code["language"].lower()==lang,
                    "unattributed revision")
            for row in code["samples"]:
                require(row["model"]=="qwen4" and digest(row["code"].encode())==row["sha256"],
                        "unattributed code")
            check=get("check-"+tag)
            require(check["receipt"]==hashes["v20-port-"+tag+".json"] and
                    check["language"]==code["language"] and
                    check["planned"]=={k:len(vectors(k,count)) for k in TARGETS}, "changed check")
            if not oracle:
                oracle=check["oracle_sha256"]
            r=check["result"]
            require(oracle==check["oracle_sha256"] and check["passed"]==(r["exit_code"]==0),
                    "inconsistent result")
            if lang=="blood":
                body="\n\n".join(row["code"] for row in code["samples"])
                require(r["engine"]=="vm" and r["code_sha256"]==digest(body.encode()),"different VM program")
                if check["passed"]:
                    require(r["executed"]==1 and r["passed"]==1 and not r["cached"], "missing VM test")
            else:
                require(check["passed"]==(r["mismatches"]=={}),"invalid Rust differential")
            history.append(dict(tag=tag,phase=r["phase"],passed=check["passed"]))
        results[lang]=dict(source=source["source"],trials=history,planned=check["planned"],
                           passed=check["passed"],vectors=sum(check["planned"].values()))
    shared=get("check-rust-shared")
    reference=get("check-blood-last")
    require(shared["receipt"]==hashes["v20-port-rust-final.json"] and shared["passed"]
            and shared["result"]["exit_code"]==0 and shared["result"]["mismatches"]=={}
            and shared["oracle_sha256"]==reference["oracle_sha256"]
            and shared["planned"]==reference["planned"],"unmatched common vector set")
    return results


def assess(folder):
    hashes={}
    def get(name):
        file=folder/f"v20-{name}.json"
        data=file.read_bytes()
        hashes[file.name]=sha256(data).hexdigest()
        return json.loads(data)

    approvals={}
    for pool,keys in ((fixtures,("baseline","current")),(positional,("previous-order","current-order","recheck-order")),
                      (holdout,("regression",)),(blind,("baseline-blind","final-blind"))):
        selected,_=pool()
        for name in keys:
            approvals[name]=judge(get(name),selected)
    initial=get("before-order")
    require(not initial["complete"] and initial["rows"]==get("previous-order")["rows"][:21],
            "partial baseline was silently replaced")
    control=get("risk")
    approvals["risk"]=judge(control,route_cases())
    routes={}
    for row in control["rows"]:
        vote=row["judge"]
        target=vote["routing"]["target"]
        require((target=="strong")==("review" in vote) and row["approved"]==row["expected"],"incorrect risk routing")
        routes[row["category"]]=target
    require(set(routes.values())=={"manual","local","strong"},"untested route")
    result=dict(schema="miao.assessment20",approvals=approvals,routing=routes,
                joint=[workspaces(get(n)) for n in ("workspace-py-final","workspace-go")])
    result["cooperation"]=collaboration(get)
    workspaces(get("workspace-py"))
    result["rule_replay"]=replay(get("final-blind"))
    result["controls"]=history([get("history-control"),get("history-fixed")],"offline")
    result["history"]=history([get("history")],"strata")
    variants=get("history-variants")["results"]
    require([v["admitted"] for v in variants]==[True,True,True,False] and
            all(v["trial"]["ok"] and v["evidence"]["count"]==128 for v in variants[:3])
            and variants[3]["evidence"]["example"]["input"]=="!", "missing variant control")
    retry=get("history-retry")
    require(retry["prior"]==hashes["v20-history.json"] and all(
        result["history"][r["id"]]["error"]==r["previous_error"] for r in retry["samples"]),
        "inconsistent prior errors")
    failed={key for key,r in result["history"].items() if not r["success"]}
    result["retry"]=history([retry],"strata",failed)
    result["guided"]=history([get("guided")],"strata",SITES)
    attempts={}
    passed=set()
    for name in ("repairs","narrow","locate","contract","truth","assemble"):
        report=get(name)
        attempts[name]=verify_report(report)
        passed.update(r["id"] for r in report["rows"] if r["passed"])
    result.update(repair_trials=attempts,recovered=sorted(passed))
    require(get("truth")["rows"][0]["decision"]==get("assemble")["rows"][0]["decision"]
            and get("assemble")["rows"][0]["prior_sha256"]==hashes["v20-truth.json"],
            "changed decision")
    result["ports"]=ports(get,hashes)
    sdk=get("sdk")
    require(sdk["schema"]=="miao.plugin.v1" and sdk["tool_calls"]==1 and sdk["model_calls"]==0
            and sdk["published"]==["mcp__words__stats"] and all(sdk[k] for k in (
                "passed","handshake","allowlist","invalid_arguments_rejected",
                "wrong_fingerprint_rejected","denied_without_dispatch","stale_approval_rejected")),
            "incomplete plugin approval")
    result["sdk"]=sdk["schema"]
    result["evidence"]=hashes
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder",type=Path,required=True)
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    result=assess(args.folder)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print("Verified",len(result["evidence"]),"receipts")
