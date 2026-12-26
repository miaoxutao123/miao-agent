"""Run the fixed panel acceptance scenario on a new isolated fixture only."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent


def run(a):
    env={k:v for k,v in os.environ.items() if k.upper() in {
         "SYSTEMROOT","WINDIR","PATH","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA","PROGRAMFILES",
         "PROGRAMFILES(X86)","PROGRAMDATA","COMSPEC","LANG","HOMEDRIVE","HOMEPATH","MIAO_STRATA_KEY"}}
    out=a.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    tools=[
        [a.office_python.resolve(strict=True),"-B","-X","utf8",HERE/"office_panel_b9.py","--out",out],
        [sys.executable,"-B","-X","utf8",HERE/"bridge_browser_b9.py","--native-tests",
         a.native_tests.resolve(strict=True),"--folder",out],
        [a.blender.resolve(strict=True),"--background","--factory-startup","--disable-autoexec","-t","4",
         "--python-exit-code","1","--python",HERE/"panel_blender_b9.py","--",out],
        [sys.executable,"-B","-X","utf8",HERE/"kicad_panel_b9.py","--folder",out,"--output",out,
         "--cli",a.kicad_cli.resolve(strict=True)]]
    for label,args in zip(("Visio","Chrome","Blender","KiCad"),tools):
        print("Checking",label,flush=True)
        child_env=dict(env)
        if label!="Chrome":child_env.pop("MIAO_STRATA_KEY",None)
        subprocess.run(args,check=True,env=child_env,cwd=out,timeout=300)
    print("Verified the same panel in four applications.")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--office-python",type=Path,required=True,help="trusted local CPython with pywin32")
    p.add_argument("--native-tests",type=Path,required=True,help="trusted test binary compiled from this checkout")
    p.add_argument("--blender",type=Path,required=True)
    p.add_argument("--kicad-cli",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__:p.error("requires assertions")
    run(a)
