"""Offline adapter checks in fresh synthetic application workspaces."""
from argparse import ArgumentParser
import json
import re
from zipfile import ZipFile
from pathlib import Path
from tempfile import TemporaryDirectory
import rc_apps


def exercise(root,app):
    name="材料演示"
    if app=="blender":
        arr=[dict(kind="box",id="平台",x=-20,y=12,z=3,w=74,h=31,t=4,color="#F74133",
                  holes=[dict(x=-45,y=10,d=4),dict(x=6,y=18,d=7)]),
             dict(kind="cylinder",id="Ring 2",x=6,y=18,z=11,d=15,t=12,color="#19335A",
                  holes=[dict(x=6,y=18,d=7)])]
    else:
        arr=[dict(kind="rect",id="Main Box",x=10,y=0,w=100,h=45,color="#29807A",text="演示 说明"),
             dict(kind="circle",id="橙色标注",x=-55,y=-12,d=9,color="#FF0000"),
             dict(kind="line",id="marker-1",x=-40,y=24,x2=55,y2=31),
             dict(kind="label",id="title",x=0,y=-37,w=40,h=10,text="运转测试",size=14)]
    def action(op,**options):
        r=rc_apps._execute(root,dict(name=name,action=app+"_"+op,**options))
        print(op,r["version"],r["files"],flush=True)
        return r
    initial=action("write",items=arr)
    actual={e["id"]:e for e in initial["items"]}
    for row in arr:
        match=actual[row["id"]]
        for k,v in row.items():
            assert match[k]==v, (k,v,match)
    assert initial["reopened"]
    if app=="blender":
        assert [s["euler"] for s in initial["solids"]]==[-2,0]
    fixed=action("write",mode="patch",items=[dict(id=arr[0]["id"],color="#FFEE11")],remove=[arr[1]["id"]])
    assert len(fixed["items"])==len(arr)-1
    verified=action("inspect")
    assert fixed["items"]==verified["items"]
    assert fixed["items"][0]["color"]=="#FFEE11"
    native=verified["files"][0]
    assert initial["sha256"][native]!=fixed["sha256"][native]==verified["sha256"][native]
    previews=[(root/item).read_bytes() for item in verified["files"][1:]]
    if app=="visio":
        assert b"<svg" in previews[0]
        with ZipFile(root/native) as z:
            core=z.read("docProps/core.xml")
            assert all(v==b"MiaoAgent" for v in re.findall(
                rb"<(?:dc:creator|cp:lastModifiedBy)>([^<]+)",core))
            xml=b"".join(z.read(n) for n in z.namelist() if n.endswith((".xml",".rels")))
            assert not re.search(rb"(?i)(?:(?<![a-z])[a-z]:[\\/]|file:/|[\\/]users[\\/])",xml+previews[0])
    else:
        assert previews[0].startswith(b"\x89PNG") and len(previews[1])>84
        assert b"tEXtFile\x00" not in previews[0]
    (root/native).write_bytes(b"simulated external edit")
    assert not rc_apps.execute(root,dict(name=name,action=app+"_inspect"))["ok"]
    return dict(version=verified["version"],initial_objects=len(arr),reopened=True,patch=True,
                external_changes_blocked=True,verified=verified["items"],exports=[len(b) for b in previews])


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--app",required=True,choices=("visio","blender"))
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    if not __debug__ or args.output and args.output.exists():
        p.error("enable assertions and select fresh output")
    with TemporaryDirectory(prefix="rc-app-test-") as tmp:
        r=exercise(Path(tmp),args.app)
        print("PASS",args.app,r["version"])
        if args.output:
            with args.output.open("x",encoding="utf-8") as f:
                json.dump(r,f,ensure_ascii=False,indent=2)
