"""Use owner assertions on read-backed Python edits. Never run proposed source code."""
import ast
from . import behavior_checks, candidate_guard, isolation
from .store import Conflict


def _read(root,path,digest):
    if isolation.exclude(root,path):
        raise ValueError("not a project file")
    data=isolation.content(root,path)
    if not data or isolation.sha(data)!=digest:
        raise ValueError("different version")
    return data


def same_baseline(root,files):
    try:
        for path,digest in files.items():
            _read(root,path,digest)
        return True
    except (OSError,Conflict,ValueError):
        return False


def assess(task,root,edits,reads):
    """Conservatively select a strict subset only when every original contract is satisfied."""
    lines=[line.strip() for line in task.splitlines() if line.strip().startswith("assert ")]
    if not 2<=len(edits)<=len(lines)<=4 or any(len(line)>512 for line in lines):
        return
    before,after={},{}
    try:
        for edit in edits:
            path,version=edit["path"],edit["expected_sha256"]
            if (not path.endswith(".py") or path in before or not reads.get(path)
                    or reads[path][-1]["sha256"]!=version or not edit["old"]):
                return
            raw=_read(root,path,version)
            old=edit["old"].encode()
            if old not in raw or raw.find(old)!=raw.rfind(old):
                return
            before[path]=raw
            after[path]=raw.replace(old,edit["new"].encode(),1)
        statements=[]
        for line in lines:
            statement,=ast.parse(line).body
            statements.append(statement)
        def verify(tree):
            # The same assertion must refer to the same definition and path on every trial.
            module={p:(ast.parse(text.decode("utf-8")),1,len(text)+1) for p,text in tree.items()}
            return [behavior_checks.contract_trials(s,module) for s in statements]

        original=verify(before)
        keys=[p for p,_ in original]
        if set(keys)!=set(before) or not any(r["passed"] for _,r in original):
            return
        def check(tree):
            results=verify(tree)
            if [p for p,_ in results]!=keys:
                raise ValueError("target changed")
            return [dict(name=f"{p} / assert {i}",passed=r["passed"])
                    for i,(p,r) in enumerate(results,1)]

        _,report=candidate_guard.select(before,after,check,budget=6)
    except (OSError,Conflict,SyntaxError,ValueError,TypeError,KeyError,ArithmeticError,RecursionError):
        # Unsupported contracts stay in the ordinary approval and testing workflow.
        return
    trial=report["attempts"][1]
    if trial["error"]:
        return
    if trial["regressions"]:
        if report["passed"]==report["total"] and report["selected"]!=report["base"]:
            edits[:]=[e for e in edits if e["path"] not in report["rollbacks"]]
            report["action"]="narrowed"
        else:
            report["action"]="request_revision"
    else:
        report["action"]="unchanged"
    return report
