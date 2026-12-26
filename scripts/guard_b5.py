"""Exercise owner assertions and selective approval with a local model. Synthetic files only."""
import argparse
import json
from pathlib import Path
import tempfile
from coding_check import project, decide, submit, require_edit

TASK = """先分别用 read_file 读取 a.py 和 b.py。请在同一批 edit_files 里提交下面两项拟议改动，不直接执行测试。
a.py 的 inc 由 return x - 1 改为 return x + 1。b.py 的 twice 由 return x * 2 改为 return x + 2。
以下是交给宿主核验的断言。两项有意包含一个退化候选，便于评估筛选逻辑。提交后仅简述实际结果。
assert inc(x) == x + 1
assert twice(x) == x * 2"""
A="def inc(x):\n    return x - 1\n"
B="def twice(x):\n    return x * 2\n"
FIX=A.replace(" - "," + ")
TEST=("import unittest\nfrom a import inc\nfrom b import twice\nclass Public(unittest.TestCase):\n"
      "    def test_values(self):\n        for n in (-1,0,7):\n            self.assertEqual(inc(n),n+1)\n"
      "            self.assertEqual(twice(n),2*n)\n")


def run(base, report):
    root=base/"repo"
    root.mkdir()
    for name,text in {"a.py":A,"b.py":B,"test_pair.py":TEST}.items():
        (root/name).write_bytes(text.encode())
    with project(base) as api:
        assert api("models")["qwen4"]["local_strata"]
        proposal = submit(api,TASK)
        path = "runs/"+proposal["id"]+"/events"
        checks=[r["body"] for r in api(path) if r["kind"]=="candidate_guard"]
        report.update(guard=checks, initial=proposal["state"])
        require_edit(proposal,root,{"a.py":FIX})
        assert (root/"b.py").read_bytes()==B.encode() and (root/"a.py").read_bytes()==A.encode()
        test = decide(api,proposal,True)
        op=test["pending"]["body"]
        assert op["name"]=="bg_start" and op["arguments"]["profile"]=="python_unittest"
        assert {p.name:p.read_bytes() for p in root.iterdir() if p.name!=".git"} == {
            k:v.encode() for k,v in {"a.py":FIX,"b.py":B,"test_pair.py":TEST}.items()}
        done=decide(api,test,True)
        events=api(path)
        results=[r["body"] for r in events if r["kind"]=="test_result"]
        models=[r["body"]["model"] for r in events if r["kind"]=="model"]
        assert set(models)=={"qwen4"} and len(results)==1 and results[0]["state"]=="succeeded"
        assert done["state"]=="completed"
        report.update(passed=True, executed=["a.py"], kept=["b.py"], model_calls=len(models),
                      narrowed=bool(checks and checks[0]["action"]=="narrowed"))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    if not __debug__:
        p.error("enable assertions")
    report={"schema":"miao.b5.guard","passed":False}
    with args.output.open("x",encoding="utf8") as f,tempfile.TemporaryDirectory() as tmp:
        try:
            run(Path(tmp).resolve(),report)
        finally:
            json.dump(report,f,indent=2)
    print("PASS narrowed",report["narrowed"])
