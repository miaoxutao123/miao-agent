"""Evaluate a finite set of reviewed file combinations. Never publish, import or install a draft."""
import argparse
from pathlib import Path
import sys
import tempfile

import greenfield_b3 as g
import greenfield_b3_verify as verify
from rework_b4 import work
sys.path.insert(0,str(g.ROOT/"agentflow"))
from miao.candidate_guard import select


def assess(tree):
    with tempfile.TemporaryDirectory(prefix="miao-candidate-") as t:
        root = Path(t).resolve()
        for path,value in tree.items():
            g.fresh(root/path,value)
        result = verify.assess(lambda ops:verify.invoke(root,tree,ops),
                               lambda:g.read(root/"probe.sqlite3").startswith(b"SQLite format 3\x00"),True)
        for row in result:
            if not row["passed"]:
                print(row["name"],row.get("detail","").splitlines()[-1][:140],flush=True)
        print("passed",sum(r["passed"] for r in result),"/",len(result),flush=True)
        return result


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent",required=True)
    parser.add_argument("--run",required=True)
    parser.add_argument("--reviewed-sha256",required=True)
    parser.add_argument("--candidate-sha256",required=True)
    parser.add_argument("--acceptance",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--budget",type=int,default=6)
    parser.add_argument("--observed",action="append",default=[])
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a new receipt")
    if args.acceptance:
        before,after,revision = work(g.folder(args.parent),args.reviewed_sha256,
                                     args.acceptance.resolve(),g.folder(args.run),observed=args.observed)
        if revision != args.candidate_sha256:
            parser.error("candidate changed since review")
    else:
        before,_ = verify.checked(g.folder(args.parent),args.reviewed_sha256)
        after,_ = verify.checked(g.folder(args.run),args.candidate_sha256)
    _,report = select(before,after,assess,args.budget)
    g.fresh(args.output.resolve(),g.encode(report))
    print("selected",report["selected"],report["passed"],"/",report["total"],"restored",report["rollbacks"])


if __name__ == "__main__":
    run()
