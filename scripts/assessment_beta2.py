"""Replay Beta 2 measurements offline, without running generated code, network or model access."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from assessment20 import judge, require
from assessment_beta import repairs
from history_beta import CASES
import blind_beta2 as blind
import branches_team as team
import history_extra_beta2 as extra
from miao.behavior_checks import owner_checks
from miao.patch_equivalence import tree_digest
from supervision_beta2 import fixtures
from upgrade_beta2 import PIN


def supervise(report):
    questions, sources = fixtures()
    summary = judge(report, questions)
    require(summary["fingerprint"]=="fa1274506967dad9d478a7e7574d0109489c212a4c86e4900f297a7c41da06a3",
            "changed supervision cohort")
    for item in report["rows"]:
        path = item["path"]
        after = sources[item["case"]].replace(item["old"], item["new"])
        evidence = {}
        owner_checks(item["task"], {path:(after, 2, len(after.splitlines()))}, {path:evidence})
        check, = evidence["checks"]
        require(check["passed"] is item["expected"] and check["domain"] == "piecewise_integers"
                and check | {"path":path} in item["judge"]["checks"], "unverified supervision witness")
    return summary


def assess(folder):
    evidence = {}
    def file(relative):
        path = folder / relative
        evidence[relative] = sha256(path.read_bytes()).hexdigest()
        return path

    def get(name):
        return json.loads(file(name+".json").read_bytes())

    def draft_files(name, report):
        for row in report["samples"]:
            path = file(f'{name}.drafts/{row["id"]}.json')
            require(evidence[path.relative_to(folder).as_posix()] == row["trace"]["draft_sha256"],
                    "changed draft contents")

    data, fingerprint = blind.freeze()
    controls = get("beta2-blind-controls")
    require(fingerprint == blind.MANIFEST == controls["manifest"] and controls["results"] == blind.controls(data),
            "changed controls")
    initial = folder/"beta2-blind.json"
    rounds = {}
    for tag in ("beta2-blind","beta2-blind-retry","beta2-diagnostic"):
        receipt = blind.replay(file(tag+".json"), data, None if tag=="beta2-blind" else initial)
        draft_files(tag,receipt)
        rows = {}
        for r in receipt["samples"]:
            trace = r["trace"]
            rows[r["id"]] = dict(repo=r["repo"],files=r["files"],success=r["ok"],reason=r["reason"],
                                checked=r.get("checked",0), dependencies=len(trace.get("dependencies",[])),
                                tokens=sum(c["usage"]["total_tokens"] for c in trace["calls"]))
        rounds[tag] = rows
    history = {name:repairs(get(name),CASES) for name in ("beta-final","b2-history")}
    cases, records, manifest = extra.cohort()
    extended = get("beta2-extra")
    baseline = get("beta2-extra-offline")
    draft_files("beta2-extra", extended)
    for receipt, mode in ((extended,"strata"),(baseline,"offline")):
        require(receipt["manifest"]==manifest and receipt["records"]==records and receipt["complete"]
                and receipt["mode"]==mode and receipt["planned"]==list(cases)==[r["id"] for r in receipt["samples"]]
                and receipt["passed"]==sum(r["ok"] for r in receipt["samples"]), "changed history cohort")
    extras = {}
    for r, control in zip(extended["samples"], baseline["samples"], strict=True):
        key = r["id"]
        fixture = cases[key]
        case, files, policy, choices = fixture
        candidate = extra.recover(fixture, r["trace"], extra.draft_path(folder/"beta2-extra.json", key))
        ident, bound = extra.bind(fixture, candidate)
        require(r["variant"] == ident and r["ok"] == (ident is not None), "changed history selection")
        ref = control["tests"]
        require(not ref["seed"]["passed"] and not ref["negative"]["passed"]
                and ref["candidate"]["passed"] and ref["reference"]["passed"], "missing control")
        if r["ok"]:
            path, = case.faults
            approved = choices[ident].image(files[path])
            proof = r["tests"]["isolated"]
            require(r["image_sha256"] == bound and proof["scope_sha256"] == policy.scope
                    and proof["seed_sha256"] == policy.fingerprint
                    and proof["image_sha256"] == tree_digest(case.seed() | {path:approved})
                    and all(r["tests"][k]==v for k,v in ref.items() if k!="isolated"), "unbound historical variant")
        extras[key] = dict(repo=records[key]["repo"], success=r["ok"],variant=ident,
                           tests=r.get("tests",{}).get("project_tests",{}))
    pair = get("b2-pair")
    require(pair["ok"] and pair["mode"]=="strata" and pair["first_attempt"]["exact"]
            and pair["approvals"]==2 and pair["reads"]==2 and pair["test_passed"] and pair["review"]=="pass"
            and pair["original_intact"] and not pair["published"],"incomplete pair")
    sdk = get("b2-sdk")
    plus, minus = (sdk["rehearsal"][name] for name in ("compatible","negative_control"))
    require(sdk["passed"] and sdk["tool_calls"]==1 and sdk["model_calls"]==0 and plus["passed"]
            and not minus["passed"] and minus["rejected"][0]["rule"]=="maxLength"
            and not plus["tool_calls"] and not minus["tool_calls"], "invalid plugin rehearsal")
    migration = get("upgrade-beta2")
    require(migration["beta1_sha256"]==PIN and migration["dispatched"]==0 and
            all(v is True for k,v in migration.items() if k not in ("beta1_sha256","dispatched")), "migration failed")
    earlier = [get("b2-team"),get("b2-team-proxy")]
    require([len(r["calls"]) for r in earlier]==[1,2] and all(r["calls"][0]["via_proxy"] for r in earlier),
            "incorrect interrupted team trials")
    full = get("b2-team-final")
    verdict = team.replay(full)
    return dict(schema="miao.beta2.audit",manifest=fingerprint,rounds=rounds,history=history,extra=extras,
                inputs=sum(r["controls"]["original"]["checked"] for r in controls["results"]),
                supervision=supervise(get("b2-supervision")), pair=pair["selection"], team=verdict,
                spent_micros=sum(r["spent_micros"] for r in [*earlier,full]),evidence=evidence)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args=cli.parse_args()
    result=assess(args.folder)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print("Verified",len(result["evidence"]),"evidence files")
