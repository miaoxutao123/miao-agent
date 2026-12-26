"""One action per invocation. Named, editable Visio and Blender outputs with native readback."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


FIELDS = {"visio":{"rect":"w h","label":"w h","circle":"d","line":"x2 y2"},
          "blender":{"box":"z w h t","cylinder":"z d t"}}
EXT = {"visio":(".vsdx",".svg"),"blender":(".blend",".png",".stl")}
COLORS = {"rect":"#DCECE7","circle":"#F6BF75","line":"#305D60","label":"#193C43",
          "box":"#29807A","cylinder":"#CE713E"}
ID = re.compile(r"[A-Za-z0-9_\-\u3400-\u9fff][A-Za-z0-9 _\-\u3400-\u9fff]*")


def check(ok,message):
    if not ok:
        raise ValueError(message)


def identifier(s):
    check(isinstance(s,str) and ID.fullmatch(s) and s==s.strip() and len(s.encode())<=60
          and not re.fullmatch(r"CON|AUX|PRN|NUL|(?:COM|LPT)\d",s,re.I),
          "Use 1-60 UTF-8 bytes of letters, digits, Chinese, internal spaces, hyphen or underscore for IDs and stems.")
    return s


def number(v,k):
    low=.01 if k in ("w","h","t","d") else -5000
    check(type(v) in (int,float) and low<=v<=5000,f"{k} must be {low}..5000 mm")
    return round(v,5)


def canonical(app,row):
    key=identifier(row["id"])
    kind=row["kind"]
    check(isinstance(kind,str) and kind in FIELDS[app],f"unsupported {app} shape")
    dims=["x","y"]+FIELDS[app][kind].split()
    optional=["text","size"] if app=="visio" else ["holes"]
    extra=set(row)-set(dims+optional+["id","kind","color"])
    check(not extra,"unsupported properties on "+key+": "+",".join(sorted(extra))[:90])
    color=row.get("color",COLORS[kind])
    check(isinstance(color,str) and re.fullmatch("#[a-fA-F0-9]{6}",color),"color must be #RRGGBB")
    clean=dict(id=key,kind=kind,color=color.upper())
    clean.update((k,number(row[k],k)) for k in dims)
    if app=="visio":
        text,size=row.get("text",""),row.get("size",10)
        check(isinstance(text,str) and len(text)<=800 and all(c.isprintable() or c=="\n" for c in text),
              "text must be printable, up to 800 characters")
        check(type(size) in (int,float) and 3<=size<=144,"size must be 3..144 points")
        if kind=="line":
            check((clean["x"],clean["y"])!=(clean["x2"],clean["y2"]),"zero-length line")
        if kind=="label":
            check(text.strip(),"label requires text")
        if text:
            clean.update(text=text,size=size)
        return clean
    holes=row.get("holes",[])
    check(isinstance(holes,list) and len(holes)<=48,"holes must be a list of up to 48 bores")
    if holes:
        clean["holes"]=[]
    for item in holes:
        check(isinstance(item,dict) and set(item)=={"x","y","d"},"holes need absolute x,y and d")
        hole={k:number(item[k],k) for k in ("x","y","d")}
        dx,dy,r=abs(clean["x"]-hole["x"]),abs(clean["y"]-hole["y"]),hole["d"]/2
        if kind=="box":
            inside=dx+r < clean["w"]/2 and dy+r < clean["h"]/2
        else:
            inside=math.hypot(dx,dy)+r < clean["d"]/2*math.cos(math.pi/96)
        check(inside,"bore touches or leaves "+key+". Use absolute XY centres inside the material.")
        for other in clean["holes"]:
            check(math.hypot(other["x"]-hole["x"],other["y"]-hole["y"])>r+other["d"]/2,
                  "overlapping bores in "+key)
        clean["holes"].append(hole)
    return clean


def merge(app,data,previous):
    mode=data.get("mode","replace")
    check(mode in ("replace","patch"),"mode must be replace or patch")
    check(mode=="patch" or "remove" not in data,"remove requires patch")
    entries={o["id"]:o for o in previous} if mode=="patch" else {}
    remove,items=data.get("remove",[]),data.get("items",[])
    check(isinstance(items,list) and isinstance(remove,list) and (items or remove),"expected items or removals")
    touched=set()
    for key in remove:
        check(identifier(key) in entries,"no such object to remove")
        touched.add(key)
        del entries[key]
    for raw in items:
        check(isinstance(raw,dict),"expected named shape objects")
        key=identifier(raw["id"])
        check(key not in touched,"repeated object "+key)
        touched.add(key)
        old=entries.get(key,{})
        if "kind" in raw and raw["kind"]!=old.get("kind"):
            old={}
        entries[key]=canonical(app,old|raw)
    check(1<=len(entries)<=200,"a document must contain 1..200 objects")
    check(len(set(k.casefold() for k in entries))==len(entries),"IDs must also be distinct ignoring case")
    check(sum(len(e.get("holes",())) for e in entries.values())<=120,"too many bores for one scene")
    return list(entries.values())


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def blender(spec,stage):
    binary=Path(os.environ.get("MIAO_BLENDER",r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"))
    check(binary.is_absolute() and binary.is_file(),"Blender unavailable. Configure MIAO_BLENDER on the host.")
    script=Path(__file__).resolve().with_name("rc_blender.py")
    job=stage/"job.json"
    job.write_text(json.dumps(spec,ensure_ascii=False),encoding="utf8")
    env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","PROGRAMFILES",
            "PROGRAMDATA","COMSPEC","APPDATA","LOCALAPPDATA","USERPROFILE","PATH","HOME"}}
    proc=subprocess.run([binary,"--background","--factory-startup","--disable-autoexec","-t","4",
                         "--python-exit-code","1","--python",script,"--",job],env=env,cwd=stage,
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,timeout=180,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    report=stage/"readback.json"
    check(proc.returncode==0 and report.is_file(),"Blender could not validate the scene")
    result=json.loads(report.read_bytes())
    if "error" in result:
        raise ValueError(result["error"])
    return result


def verified_items(requested, actual):
    """Compare independent measurements, not the order the application returned objects in."""
    def matches(key,value,other):
        if key=="holes":
            unseen=list(other)
            for hole in value:
                hit=next((h for h in unseen if all(abs(h[k]-hole[k])<=.01 for k in ("x","y","d"))),None)
                if hit is None:
                    return False
                unseen.remove(hit)
            return not unseen
        if type(value) in (int,float):
            return type(other) in (int,float) and abs(value-other)<=.01
        return value==other
    by_id={r["id"]:r for r in actual}
    check(len(actual)==len(by_id)==len(requested),"native object count changed")
    for row in requested:
        other=by_id.get(row["id"])
        check(other and row.keys()==other.keys(),"native properties changed for "+row["id"])
        for key,value in row.items():
            check(matches(key,value,other[key]),f"native {key} mismatch for {row['id']}")


def _execute(folder,data):
    check(isinstance(data,dict),"expected an object")
    action=data["action"]
    check(isinstance(action,str),"action must be a string")
    app,_,verb=action.partition("_")
    check(app in FIELDS and verb in ("write","inspect"),"unknown application action")
    write=verb=="write"
    allowed={"name","action","preview"}
    if app=="blender":
        allowed.add("stl")
    if write:
        allowed.update({"items","remove","mode"})
    check(data.keys()<=allowed,"unexpected action fields")
    name=identifier(data["name"])
    root=Path(folder).resolve(strict=True)
    private=root/".rc-apps"
    private.mkdir(exist_ok=True)
    check(private.resolve()==private and private.is_dir(),"invalid state directory")
    native,preview,*solid=EXT[app]
    path=root/(name+native)
    manifest=private/(name+native+".json")
    check(manifest.resolve()==manifest,"invalid state path")
    saved=json.loads(manifest.read_bytes()) if manifest.exists() else {}
    if saved:
        check(path.is_file() and path.resolve()==path and digest(path)==saved["sha256"],"native file changed")
    else:
        check(write and data.get("mode","replace")=="replace","no managed document with this name")
        check(not path.exists() and not path.is_symlink(),"choose a new name. This file is not managed.")
    requested={native}
    for flag,ext in [("preview",preview),*[("stl",s) for s in solid]]:
        value=data.get(flag,not write)
        check(type(value) is bool,f"{flag} must be true or false")
        if value or write and ext in saved.get("exports",{}):
            requested.add(ext)
    for ext in requested-{native}:
        output=root/(name+ext)
        if output.exists() or output.is_symlink():
            check(output.is_file() and output.resolve()==output and saved.get("exports",{}).get(ext)==digest(output),
                  "export name collides with another or externally modified file")
    spec=dict(name=name,write=write,preview=preview in requested,stl=".stl" in requested)
    if write:
        spec["items"]=merge(app,data,saved.get("items",[]))
    with tempfile.TemporaryDirectory(prefix="stage-",dir=private) as tmp:
        stage=Path(tmp)
        if not write:
            shutil.copyfile(path,stage/path.name)
        if app=="visio":
            if __package__:
                from .rc_visio import process
            else:
                from rc_visio import process
            result=process(spec,stage)
        else:
            result=blender(spec,stage)
        outputs=[stage/(name+ext) for ext in EXT[app] if ext in requested]
        hashes={p.name:digest(p) for p in outputs}
        original=spec["items"] if write else saved["items"]
        verified_items(original,result["items"])
        if not write:
            check(hashes[path.name]==saved["sha256"],"inspect modified the native file")
        exports={**saved.get("exports",{}),**{p.suffix:hashes[p.name] for p in outputs[1:]}}
        state=dict(sha256=hashes[path.name],items=original,exports=exports)
        meta=stage/"managed.json"
        meta.write_text(json.dumps(state,ensure_ascii=False),encoding="utf8")
        for p in outputs if write else outputs[1:]:
            p.replace(root/p.name)
        meta.replace(manifest)
    return dict(ok=True,action=action,name=name,files=list(hashes),sha256=hashes,**result)


def execute(root,request):
    try:
        return _execute(root,request)
    except KeyError as exc:
        return {"ok":False,"error":"missing field "+str(exc.args[0])[:80]}
    except (TypeError,ValueError) as exc:
        return {"ok":False,"error":str(exc)[:180]}
    except subprocess.TimeoutExpired:
        return {"ok":False,"error":"application timed out"}
    except Exception as exc:
        return {"ok":False,"error":"application error: "+type(exc).__name__}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    args=parser.parse_args()
    try:
        request=json.loads(sys.stdin.buffer.read(1048577))
    except ValueError:
        result={"ok":False,"error":"invalid JSON"}
    else:
        result=execute(args.root,request)
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8")+b"\n")
