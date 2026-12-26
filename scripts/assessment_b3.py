"""Verify the Beta 3 evidence bundle locally. No HTTP, tool dispatch or execution of generated applications."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

import greenfield_b3 as draft
import greenfield_b3_rework as rework
import greenfield_b3_ui as ui
import greenfield_b3_verify as verifier


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def assess(root):
    root = root.resolve(strict=True)
    def read(name):
        return json.loads(draft.read(root/name))

    search = []
    for name in ("anysearch", "anysearch-code"):
        data = read(name+".json")
        tool = "mcp__anysearch__search"
        require(data["authenticated"] and data["passed"] and data["pending"]
                and data["tools"] == data["dispatches"] == [tool] and data["state"] == "completed"
                and data["origin"] == "https://api.anysearch.com" and data["quoted_source"]
                and data["approved_query"] == "site:docs.python.org pathlib Path python"
                and "https://docs.python.org/3/library/pathlib.html" in data["source_links"]
                and data["status"] == "ok" and data["model_calls"] == ["qwen4","qwen4"]
                and re.fullmatch("[0-9a-f]{64}",data["response_sha256"]), "invalid search receipt")
        search.append(data.get("mode", "single"))
    require(search == ["single", "code"], "missing coding or chat search")

    self_tests = []
    for n in (1,2):
        report = read(f"session-{n}.json")
        samples = report["samples"]
        require([s["case"] for s in samples] == ["status","compact","budget","fork","continue"]
                and all(m["model"]=="qwen4" for s in samples for m in s["models"])
                and all(s["passed"] for s in samples[:4]), "invalid management coverage")
        require(samples[1]["replies"][0]["result"]["compacted"]
                and samples[2]["replies"][0]["result"]["context_bytes"]==8192, "missing budget change")
        parent, child = [s["run"] for s in samples[-2:]]
        marker, = re.findall(r"\b[0-9A-F]{10}\b",parent["text"])
        exact = child["answer"].strip() == marker
        require(child["parent_run"]==parent["id"] and marker in parent["fork"]["summary"]
                and child["session"]==parent["fork"]["session"] and marker in child["answer"]
                and not child["self_manage"] and samples[-1]["passed"] == exact == report["passed"],
                "incorrect handoff or score")
        self_tests.append(sum(s["passed"] for s in samples))

    meta, answers, steps, chain, problem = draft.replay(root/"alpha")
    require(meta["cloud"] and meta["openai_proxy"] == draft.PROXY and meta["kimi_proxy"] == draft.PROXY
            and not problem and chain == rework.CHECKPOINT and draft.bundle(answers)[1] == rework.ALPHA,
            "invalid initial candidate")
    repaired, tip, rejected = rework.process_edits(root/"beta", answers)
    phases = {}
    for name, content, checkpoint in [("alpha",answers,chain), ("beta",repaired,tip)]:
        report = read(name+"/acceptance.json")
        rows = report["checks"]
        require(report["reviewed_sha256"]==draft.bundle(content)[1] and report["checkpoint"]==checkpoint
                and report["verifier_sha256"]==sha256(Path(verifier.__file__).read_bytes()).hexdigest()
                and report["ui_smoke"] and len(rows)==len({r["name"] for r in rows})==11
                and report["passed"] == all(r["passed"] for r in rows), "changed candidate or original checks")
        phases[name] = [sum(r["passed"] for r in rows),len(rows)]
    report = read("library.json")
    _, _, library_hash = ui.library_source()
    require(report["reviewed_sha256"] == library_hash and report["origin"] == "library"
            and report["ui_verifier_sha256"]==sha256(Path(ui.__file__).read_bytes()).hexdigest()
            and report["core_verifier_sha256"]==sha256(Path(verifier.__file__).read_bytes()).hexdigest()
            and report["core"] and report["passed"] and len(report["checks"])==18
            and all(r["passed"] for r in report["checks"])
            and ui.evaluate(report["observations"])==report["checks"][10:], "library differs from tested release")
    return dict(schema="miao.beta3.verification", search_modes=search, sessions=self_tests,
                greenfield_attempts=steps, greenfield=phases, rejected=list(rejected),
                library=[18,18], library_sha256=library_hash,
                evidence={p.relative_to(root).as_posix():draft.digest(draft.read(p))
                          for p in sorted(root.rglob("*.json")) if p.name!="summary.json"})


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    summary = assess(args.folder)
    args.output.write_bytes(draft.encode(summary))
    print("PASS",len(summary["evidence"]),"JSON files verified",summary["greenfield"],summary["sessions"])
