"""Recompute v0.18 empirical rates. Only pre-inference harness failures may be replaced."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from judge18_check import score as supervision

GROUPS = {
    "historical": ("pointer_index", "big_comma", "pointer_join", "parse_clock"),
    "tomlkit_tables": ("tomlkit_tables",),
    "toml_codec": ("toml_codec",),
    "modules": ("noon", "initials", "options", "hexcase", "eviction", "undecoded", "secondary", "order"),
}


def valid_control(row):
    return (row.get("reference", {}).get("passed") is True and row.get("seed", {}).get("state") == "failed"
            and set(row["seed"]["triggered"]) == {target["tag"] for target in row["targets"]})


def recheck(rows, new):
    old = rows[new["id"]]
    if (valid_control(old) or old.get("usage", {}).get("model_calls") or old.get("models")
            or old["phase"] not in ("seed", "reference") or not valid_control(new)
            or any(old[k] != new[k] for k in ("origins", "targets", "title", "profile"))):
        raise ValueError("recheck must repair an invalid control before model inference")
    rows[new["id"]] = new


def classify(row):
    if not valid_control(row):
        return "invalid_control"
    if set(row.get("models", ())) - {"qwen4"}:
        raise ValueError("non-local model in independent benchmark")
    if row["ok"]:
        last = row["candidates"][-1]
        if not (row.get("models") and row["state"] == "completed" and last["oracle_ok"]
                and last["full_passed"] and last["verdict"] == "pass"):
            raise ValueError("inconsistent delivery evidence")
        return "passed"
    return row.get("error") or row["phase"]


def tally(rows):
    counts = Counter(r["outcome"] for r in rows)
    total = len(rows)
    valid = total - counts["invalid_control"]
    return {"planned": total, "eligible": valid, "passed": counts["passed"],
            "rate": counts["passed"]/valid if valid else None, "outcomes": dict(counts),
            "model_calls": sum(r["calls"] for r in rows), "tokens": sum(r["tokens"] for r in rows)}


SPLITS = ("audit", "unseen", "transfer", "oss", "holdout", "dev")


def rounds(final=False, fresh=False):
    series = {} if fresh else dict(before="dev", after="dev", holdout="holdout", oss="oss")
    if final:
        series.update({"holdout-diagnostic": "holdout", "final-dev": "dev", "final-holdout": "holdout",
                       "final-oss": "oss", "transfer": "transfer", "reason-diagnostic": "dev"})
        series.update({"release-"+key: key for key in SPLITS if key != "audit"})
    if fresh or final:
        series.update({"current-"+key: key for key in SPLITS})
    return series


def assess(folder, corrections, *, final=False, fresh=False):
    files = {}
    def load(label):
        path = folder/("v18-" + label + ".json")
        data = path.read_bytes()
        files[path.name] = sha256(data).hexdigest()
        return json.loads(data)

    trials, groups = {}, {}
    for name, keys in GROUPS.items():
        batch = load(name)
        if batch["mode"] != "strata" or tuple(s["id"] for s in batch["samples"]) != keys:
            raise ValueError("missing or mismatched trial group " + name)
        for row in batch["samples"]:
            trials[row["id"]] = row
            groups[row["id"]] = "guided" if name.startswith("toml") else name
    for label in corrections:
        report = load(label)
        if report["mode"] != "strata":
            raise ValueError("expected real controls")
        for row in report["samples"]:
            recheck(trials, row)

    rows = []
    for key, row in trials.items():
        source = row["origins"][0].removeprefix("github.com/").split("@")[0]
        count = row["usage"]
        rows.append(dict(case=key, project=source, group=groups[key], outcome=classify(row),
                         seconds=row["elapsed_s"], calls=count["model_calls"] or 0,
                         tokens=count["total_tokens"] or 0))
    reports = {}
    series = rounds(final, fresh)
    seen = {}
    for name, split in series.items():
        batch = load("judge-"+name)
        if (not batch["complete"] or batch["model"] != "qwen4" or len(batch["rows"]) != batch["planned"]
                or batch["split"] != split or len({r["case"] for r in batch["rows"]}) != batch["planned"]):
            raise ValueError("incomplete approval sample")
        if seen.setdefault(split, batch["fingerprint"]) != batch["fingerprint"]:
            raise ValueError("sample fingerprint mismatch for " + split)
        reports[name] = {"fingerprint":batch["fingerprint"], **supervision(batch["rows"])}
    return dict(schema="miao.v18.results", cases=rows, projects=len({r["project"] for r in rows}),
                corrections=corrections, aggregate=tally(rows), supervision=reports, evidence=files,
                groups={key:tally([r for r in rows if r["group"] == key])
                        for key in ("historical", "guided", "modules")})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", type=Path, default=Path(".runtime"))
    cli.add_argument("--recheck", action="append", default=[])
    scope = cli.add_mutually_exclusive_group()
    scope.add_argument("--final", action="store_true", help="include historical supervision measurements")
    scope.add_argument("--fresh", action="store_true", help="only the six current supervision groups")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    result = assess(args.folder, args.recheck, final=args.final, fresh=args.fresh)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(result["projects"], result["aggregate"])
