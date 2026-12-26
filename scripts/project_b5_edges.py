"""Post-review checks, scored separately. Never import programs from a receipt."""
import argparse
import ast
from pathlib import Path
import tempfile
from project_b5 import g, ENTRY, CORE
from project_b5_verify import HEADER, invoice, grade, run, core_cases, delta_cases

D = "2024-02-29 08:00,2024-02-29 09:00"
EXTRA = [
    ("text_only","parse",[None],ValueError),
    ("embedded_newline","parse",[HEADER+'x,'+D+',"1\n"\n'],ValueError),
    ("padded_zero","parse",[HEADER+"x,"+D+","+"0"*5000+"1\n"],
     [["x","2024-02-29T08:00:00","2024-02-29T09:00:00",1]]),
    ("calendar_end","daily",[[["x","9999-12-31T22:00:00","9999-12-31T23:00:00",1000]],10],
     [invoice("x","9999-12-31",60000,10)]),
]


def evaluate(files):
    with tempfile.TemporaryDirectory() as tmp:
        result = {}
        for section, names, tests in [("core", CORE, list(core_cases())),
                                      ("increment", ENTRY, list(delta_cases())),("post_review",ENTRY,EXTRA)]:
            result[section] = grade(tests,run(Path(tmp).resolve(),{k:files[k] for k in names},tests))
        # These known implementations only use integer arithmetic when both constructs are absent.
        nodes = ast.walk(ast.parse(files["billing.py"]))
        integer = not any(isinstance(n,ast.Div) or isinstance(n,ast.Attribute) and n.attr=="total_seconds" for n in nodes)
        extra=result["post_review"]
        extra["checks"].append(dict(name="no_total_seconds_or_true_division",passed=integer))
        extra["total"]+=1
        extra["passed"]+=int(integer)
        return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,required=True)
    cli.add_argument("--reviewed-sha256",required=True)
    cli.add_argument("--example",action="store_true")
    args=cli.parse_args()
    folder=g.ROOT/"examples"/"energy" if args.example else g.folder("meter2")/"repairs"/"r2"/"repo"
    files={n:g.read(folder/n) for n in ENTRY}
    pin=g.bundle({k:data.decode() for k,data in files.items()})[1]
    if args.reviewed_sha256!=pin:
        cli.error("reviewed digest does not match")
    report=evaluate(files)
    g.fresh(args.output.resolve(),g.encode(report | {"sha256":pin,"example":args.example}))
    for k,r in report.items():
        print(k,r["passed"],"/",r["total"],[c["name"] for c in r["checks"] if not c["passed"]])
    if not all(r["passed"]==r["total"] for r in report.values()):
        raise SystemExit(1)
