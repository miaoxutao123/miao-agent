"""Real Chrome UIA test. Only the allowlisted measurement from the companion Visio fixture."""
from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
import subprocess
import json
import os

from desktop_check_b8 import local_project,run,ROOT


def read_panel(folder):
    office=json.loads((folder/"office.json").read_bytes())
    if office["sha256"]!=sha256((folder/"Panel.vsdx").read_bytes()).hexdigest():
        raise ValueError("stale drawing")
    code=office["code"]
    if code!="PANEL-120x80-P90x50-T4" or office["mm"]!=[120,80,90,50,4] or office["diameter_mm"]!=6:
        raise ValueError("fixture geometry differs from the authorized bounds")
    return code


def bridge(folder,binary,report):
    code=read_panel(folder)
    env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","PATH","TEMP","TMP","USERPROFILE",
         "PROGRAMFILES","PROGRAMFILES(X86)","LOCALAPPDATA","APPDATA","PROGRAMDATA","COMSPEC"}}
    env["PATH"]=str(ROOT/"bin")+os.pathsep+env["PATH"]
    env.update(MIAO_B9_PANEL=code,MIAO_B9_PLAN_PIPE="1")
    with local_project() as api,subprocess.Popen(
            [binary,"--ignored","--exact","perception::native::actions::tests::chrome_panel","--nocapture","--test-threads=1"],
            env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf8",errors="replace") as proc:
        for line in proc.stdout:
            if "MIAO_B9_CONTROLS=" in line:
                snapshot=json.loads(line.partition("MIAO_B9_CONTROLS=")[2])
                steps=[]
                try:
                    goal,items=snapshot["goal"],snapshot["controls"]
                    if code in json.dumps(snapshot):raise ValueError("unexpected value in planning data")
                    result=run(api,goal,items)
                    report.update(result,app=snapshot["app"])
                    if [s["action"] for s in result["steps"]]!=["fill","preview"]:
                        raise ValueError("unexpected plan")
                    steps=[result["steps"][0]|{"value":code},result["steps"][1]]
                finally:
                    print(json.dumps(steps),file=proc.stdin,flush=True)
            elif "MIAO_B9_EXECUTION=" in line:
                result=json.loads(line.partition("MIAO_B9_EXECUTION=")[2])
                report["receipt"]={k:result[k] for k in ("status","results")}
            elif "MIAO_B9_PROOF=" in line:
                report["proof"]=json.loads(line.partition("MIAO_B9_PROOF=")[2])
            elif "test result:" in line:print(line.strip()[:130])
        if proc.wait()!=0:raise RuntimeError("native verification failed")
        proof=report["proof"]
        receipt=report["receipt"]
        report["passed"]=(proof["observed"]==code and proof["field_verified"] and proof["preview_verified"]
            and proof["stale_blocked"] and receipt["status"]=="completed" and
            [(x["state"],x["after"]) for x in receipt["results"]]==[("verified","filled"),("verified","visible")])


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    p.add_argument("--native-tests",required=True,type=Path)
    a=p.parse_args()
    report=dict(schema="miao.browser.b9",passed=False)
    with (a.folder/"browser.json").open("x",encoding="utf8") as f:
        try:bridge(a.folder,a.native_tests.resolve(strict=True),report)
        finally:json.dump(report,f,ensure_ascii=False,indent=2)
    if not report["passed"]:raise SystemExit("preview mismatch")
