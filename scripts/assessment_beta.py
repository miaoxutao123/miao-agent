"""Offline integrity checks and separate scoring for 1.0 Beta. Never execute a candidate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from assessment20 import history, judge, require, replay
from blind20 import fixtures
from history_beta import CASES, MANIFEST, source_files
from miao.patch_equivalence import digest, tree_digest

ROOT=Path(__file__).resolve().parents[1]


def native(report):
    for name,h in report["source_files"].items():
        require(sha256((ROOT/"ports"/"native"/name).read_bytes()).hexdigest()==h, "native source changed")
    require(sha256((ROOT/"scripts/native_beta.py").read_bytes()).hexdigest()==report["runner_sha256"],
            "native driver changed")
    engines={"go","rust","blood"}
    verification=report["verification"]
    require(verification["frames"]==53 and all(set(verification[k])==engines for k in
            ("exact","empty_exit_0","truncated_exit_2")),"incomplete native checks")
    for name in ("rust","blood"):
        negative=verification["mutants"][name]
        require(negative["rejected"] and negative["mismatched_bytes"]>0, "missing incorrect control")
    bench={}
    for name in ("benchmark","image_benchmark"):
        group=report[name]
        require(group["frames"]==384 and group["exact_all_runs"] and group["rounds"]==9 and
                group["warmups_per_engine"]==2 and set(group["results"])==engines, "invalid benchmark")
        for result in group["results"].values():
            ns=result["samples_ns"]
            require(len(ns)==group["rounds"] and min(ns)>0 and
                    result["median_ms"]==round(median(ns)/1e6,3), "incorrect median")
        bench[name]={k:r["median_ms"] for k,r in group["results"].items()}
    return bench


def repairs(report,expected):
    require(report["mode"]=="strata" and report["manifest"]==MANIFEST and report["complete"]
            and report["planned"]==list(expected)==[r["id"] for r in report["samples"]]
            and report["passed"]==sum(r["ok"] for r in report["samples"]), "history mismatch")
    rows={}
    for r in report["samples"]:
        key=r["id"]
        trace=r["trace"]
        files=source_files(key)
        require(tree_digest(files)==trace["sources_sha256"] and digest(CASES[key][1])==trace["task_sha256"],
                "changed task or sources")
        calls=trace["calls"]
        require([c["stage"] for c in calls] in (["locate"],["locate","draft"])
                and all(c["model"]=="qwen4" for c in calls), "unexpected model trace")
        info=dict(success=r["ok"],phase=r["phase"],error=r.get("error"),
                  proposal_tokens=sum(c["usage"]["total_tokens"] for c in calls))
        if r["phase"]=="draft":
            require(not r["ok"] and not r.get("candidates"),"unbound draft counted")
        else:
            result=history([report | {"samples":[r],"planned":[key],"passed":int(r["ok"])}],"strata",[key])[key]
            info.update(result)
            if r["ok"]:
                require(r["isolated"]["scope_sha256"]==r["scope"] and r["probe"]["passed"]
                        and r["prepared_reads"]=={path:digest(files[path]) for path in trace["images"]}
                        and {path:e["sha256"] for path,e in r["equivalence"].items()}==trace["images"],
                        "unconfirmed version or image")
        rows[key]=info
    return rows


def assess(folder):
    evidence={}
    def get(name):
        f=folder/f"{name}.json"
        b=f.read_bytes()
        evidence[f.name]=sha256(b).hexdigest()
        return json.loads(b)
    prior=history([get("v20-history")],"strata")
    rounds={}
    for key in ("history","numbered","structured","focused","primary","delivery","final"):
        rounds[key]=repairs(get("beta-"+key),CASES)
    retry=get("beta-retry")
    failed=[name for name,r in rounds["final"].items() if not r["success"] and
            r["error"] in ("wrong_file_set","unapproved_variant","invalid_draft","ambiguous_match")]
    require(retry["prior"]==evidence["beta-final.json"],"mismatched retry receipt")
    recovered=repairs(retry,failed)
    checks=get("beta-adjudicated")
    require(checks["original_sha256"]==evidence["beta-focused.json"] and not checks["score_changed"]
            and checks["mode"]=="offline_posthoc","posthoc control changed")
    outcomes={}
    for item in checks["results"]:
        initial=next(r for r in get("beta-focused")["samples"] if r["id"]==item["id"])
        require(not initial["ok"] and item["draft_sha256"]==initial["trace"]["draft_sha256"]
                and item["full_image_match"] and item["behavior_passed"] and item["extra_byte_rejected"]
                and item["counterexample_control"], "missing posthoc evidence")
        outcomes[item["id"]]=item["disposition"]
    pair=get("beta-pair")
    require(pair["ok"] and pair["mode"]=="strata" and pair["first_attempt"]["exact"]
            and pair["approvals"]==2 and pair["reads"]==2 and pair["changes"]==1
            and pair["review"]=="pass" and pair["test_passed"] and pair["original_intact"]
            and not pair["published"] and not pair["first_attempt"]["fallback"],"pair incomplete")
    local=get("beta-migration")
    delivery=local["delivery"]
    require(not local["cloud"] and local["clients"] and local["state"]=="completed" and
            set(local["models"])=={"qwen4"} and delivery["compiled"]==sorted(local["order"]) and
            delivery["repairs"]==1 and delivery["full_passed"] and delivery["state"]=="passed"
            and any(f["source"]=="interface" for f in local["findings"]) and
            local["published"] and local["restored"],"incomplete local migration or rollback")
    sdk=get("beta-sdk")
    require(sdk["passed"] and sdk["tool_calls"]==1 and sdk["model_calls"]==0 and sdk["upgrade"]["handshake"]
            and sdk["upgrade"]["stale_config_rejected"],"SDK check incomplete")
    timing={}
    for name in ("native-rebuild","native-concurrent","native-idle"):
        r=get("beta-"+name)
        timing[name]=native(r)
        if name=="native-rebuild":
            original=r
        else:
            require(r["executables"]==original["executables"] and all(
                    r[k]["output_sha256"]==original[k]["output_sha256"] for k in ("benchmark","image_benchmark")),
                    "native results changed")
    questions,_=fixtures()
    votes={k:judge(get(k),questions) for k in ("v20-final-blind","beta-supervision")}
    previous_cloud=[]
    for name in ("cloud","cooperation","success","federated"):
        trial=get("beta-"+name)
        require(trial["openai_proxy"]=="127.0.0.1:10808" and not trial.get("published")
                and trial["decisions"][-1]["judge"]["review"]["verdict"]=="manual","unexpected earlier decision")
        previous_cloud.append(trial["spent_micros"])
    team=get("beta-interval")
    lo,hi=team["bounds"]
    xs=[lo-1,lo,lo+1,hi-1,hi,hi+1]
    require(team["passed"] and 1<=lo<hi<=50 and hi-lo>=3 and team["workspace_files"]==0 and not team["tools"]
            and team["inputs"]==xs and team["values"]==team["expected"]==[int(lo<=x<hi) for x in xs]
            and team["plan"]==[0,2] and team["vote"]==[1,1] and team["openai_proxy"]=="127.0.0.1:10808",
            "invalid interval receipts")
    require([(r["role"],r["model"]) for r in team["calls"]]==[
            ("design","gpt-6.2-sol"),("examples","k3.2-flash"),("read","qwen4"),("review","gpt-6.1-terra")]
            and len({r["id"] for r in team["calls"]})==4 and all(
            sha256(r["prompt"].encode()).hexdigest()==r["sha256"]
            and (not r["model"].startswith("gpt-") or r["via_proxy"]) for r in team["calls"]),
            "invalid roles, proxy or prompt digest")
    return dict(schema="miao.beta1.assessment",previous=prior,rounds=rounds,posthoc=outcomes,
                retry=recovered,interval=dict(bounds=[lo,hi],values=team["values"],spent_micros=team["spent_micros"]),
                migration=dict(files=delivery["compiled"],repairs=delivery["repairs"],restored=local["restored"]),
                pair=pair["first_attempt"],timing=timing,votes=votes,replay=replay(get("beta-supervision")),
                cloud_trials=previous_cloud,evidence=evidence)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder",type=Path,required=True)
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    summary=assess(args.folder)
    args.output.write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding="utf8")
    print("Verified",len(summary["evidence"]),"receipts")
