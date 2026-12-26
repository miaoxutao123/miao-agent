"""Create a separate, unexecuted Qwen4 candidate from a reviewed synthetic failure."""
import argparse
import json
from pathlib import Path
import tempfile

import greenfield_b3 as g
from greenfield_b3_rework import apply_edits, proposal
from greenfield_b3_verify import checked


def work(parent, pin, acceptance, out, api=None, *, observed=()):
    source, link = checked(parent, pin)
    check = json.loads(g.read(acceptance))
    if check["reviewed_sha256"] != pin or check["checkpoint"] != link:
        raise ValueError("unrelated evidence")
    # Only the final exception (no filesystem paths, stored test code, oracle or hidden inputs).
    errors = [r["detail"].splitlines()[-1][:200] for r in check["checks"]
              if r["name"]=="tk_widget_smoke" and not r["passed"]]
    answers = {n:s.decode() for n,s in source.items()}
    answers["review"] = json.loads(g.read(parent / "candidate.json"))["review"]
    changed = answers.copy()
    # Reopen just the failing UI module when later attempts reveal additional startup errors.
    errors.extend(observed)
    for name in (("app.py",) if observed else ("app.py","conversations.py","archive.py")):
        task = proposal(name,answers)
        if name == "app.py" and errors:
            task["prompt"] += "\n实机启动失败。优先解决此异常，检查同类 API 在其他调用点的用法。仅处理阻断启动的问题，先不要更改展示逻辑。\n" + "\n".join(errors)
        if observed:
            task["prompt"] += "\n以上错误按发生顺序列出。修正所有同类调用点，包括多个控件的重复使用。"
        record = out/(name + ".json")
        if api:
            print("draft",name,flush=True)
            r = api("project/propose",task)
            g.fresh(record,g.encode(dict(parent=pin, task=task, result=r)))
        item = json.loads(g.read(record))
        r = item["result"]
        if (item["task"] != task or item["parent"] != pin or r["model"] != "qwen4"
                or r["via_proxy"] or not r["request"]):
            raise ValueError("invalid proposal source")
        try:
            changed[name] = apply_edits(name, answers[name], r["text"])
            print(name,"candidate")
        except (ValueError,SyntaxError) as exc:
            print(name,"retained",type(exc).__name__)
    revised = {n:changed[n].encode() for n in source}
    digest = g.bundle(changed)[1]
    for name, data in revised.items():
        path = out / "repo" / name
        if api:
            g.fresh(path, data)
        if g.read(path) != data:
            raise ValueError("changed candidate")
    return source, revised, digest


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--parent",required=True)
    p.add_argument("--acceptance",type=Path,required=True)
    p.add_argument("--reviewed-sha256",required=True)
    p.add_argument("--run",required=True)
    p.add_argument("--status",action="store_true")
    p.add_argument("--observed",action="append",default=[],help="Additional reviewed public runtime failure, local only")
    args=p.parse_args()
    parent=g.folder(args.parent)
    target=g.folder(args.run,not args.status)
    def execute(api=None):
        _,_,digest = work(parent,args.reviewed_sha256,args.acceptance.resolve(),target,api,observed=args.observed)
        print("Candidate awaiting review",digest)
    if args.status:
        execute()
    else:
        from coding_check import project
        (target/"repo").mkdir()
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            base=Path(tmp)
            (base/"repo").mkdir()
            with project(base) as api:
                if not api("models")["qwen4"]["local_strata"]:
                    raise ValueError("requires local Qwen4")
                execute(api)
