"""File and app operations confined to a fresh private job directory."""
import ast
import html
import json
import math
import operator
import os
from pathlib import Path
import shutil
import subprocess

from .rc_browser import browse,browser,STYLE
from .rc_files import INPUT_TYPES,OUTPUT_TYPES,safe_file,sha

ROOT=Path(__file__).resolve().parents[2]
NATIVE={"visio_write","visio_inspect","blender_write","blender_inspect"}
OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,
     ast.Mod:operator.mod,ast.FloorDiv:operator.floordiv}


def arithmetic(expr):
    def number(n):
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):v=n.value
        elif isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub):v=-number(n.operand)
        elif isinstance(n,ast.BinOp) and type(n.op) in OPS:v=OPS[type(n.op)](number(n.left),number(n.right))
        else:raise ValueError("use only numbers, + - * / // % and parentheses")
        if abs(v)>1e15 or not math.isfinite(v):raise ValueError("invalid arithmetic result")
        return v
    if not isinstance(expr,str) or len(expr)>160:raise ValueError("short expression required")
    return number(ast.parse(expr,mode="eval").body)


def runtime():
    return os.getenv("MIAO_APP_PYTHON") or shutil.which("python.exe") or shutil.which("python")


def blender():
    configured=os.environ.get("MIAO_BLENDER")
    if configured:
        p=Path(configured)
        return p if p.is_absolute() and p.is_file() else None
    system=Path(os.getenv("ProgramFiles","C:/Program Files"))
    choices=sorted(system.glob("Blender Foundation/Blender */blender.exe"),reverse=True)
    if choices:return choices[0]
    candidate=shutil.which("blender")
    return Path(candidate) if candidate else None


def capabilities():
    result=["data"]
    if browser():result.append("browser")
    if runtime() and (ROOT/"scripts/rc_apps.py").is_file():
        if os.name=="nt":
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,r"Visio.InvisibleApp\CLSID"):result.append("visio")
            except OSError:pass
        if blender():result.append("blender")
    return result


def local_native(folder,request):
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "PATH","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","LOCALAPPDATA","APPDATA","PROGRAMFILES",
        "PROGRAMFILES(X86)","PROGRAMDATA","COMSPEC","LANG"}}
    if request["action"].startswith("blender_"):
        binary=blender()
        if not binary:raise ValueError("Blender unavailable")
        env["MIAO_BLENDER"]=str(binary)
    proc=subprocess.run([runtime(),"-B","-X","utf8",str(ROOT/"scripts/rc_apps.py"),"--root",str(folder)],
                        cwd=folder,env=env,input=json.dumps(request,ensure_ascii=False,allow_nan=False).encode(),
                        capture_output=True,timeout=240,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode:raise ValueError("application worker unavailable")
    result=json.loads(proc.stdout)
    if result.get("error")=="application timed out":raise subprocess.TimeoutExpired("native",180)
    if not result.get("ok"):raise ValueError(result.get("error","native error"))
    return result["files"][0],result


def publish(folder,req):
    def esc(v):return html.escape(str(v))
    title=req["title"]
    body=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'">
<title>{esc(title)}</title><style>{STYLE}</style></head><body><main><h1>{esc(title)}</h1>"""
    dependencies={}
    if not isinstance(req["sections"],list) or not req["sections"]:raise ValueError("sections required")
    for s in req["sections"]:
        if isinstance(s,str):s={"text":s}
        if not isinstance(s,dict) or s.keys()-{"heading","text","headers","rows","image","caption"}:
            raise ValueError("expected heading, text, headers, rows, image or caption")
        if s.get("heading"):body+="<h2>"+esc(s["heading"])+"</h2>"
        if s.get("text"):body+="<p>"+esc(s["text"])+"</p>"
        if s.get("rows"):
            body+="<table>"
            for k,cell in [("headers","th"),("rows","td")]:
                if not s.get(k):continue
                for row in ([s[k]] if k=="headers" else s[k]):
                    if not isinstance(row,list):raise ValueError("each row must be an array")
                    if s.get("headers") and len(row)!=len(s["headers"]):raise ValueError("columns differ from headers")
                    body+="<tr>"+"".join(f"<{cell}>{esc(v)}</{cell}>" for v in row)+"</tr>"
            body+="</table>"
        if s.get("image"):
            path=safe_file(folder,s["image"],{".svg",".png"})
            if not path.is_file():raise ValueError("inspect the native document to export a preview first")
            dependencies[path.name]=sha(path)
            body+=f'<figure><img src="{esc(path.name)}" alt="{esc(s.get("caption",path.name))}"><figcaption>{esc(s.get("caption",""))}</figcaption></figure>'
    return body+"</main></body></html>",dependencies


def matching(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and all(k in actual and matching(v,actual[k]) for k,v in expected.items())
    if isinstance(expected,list):
        return isinstance(actual,list) and len(expected)==len(actual) and all(matching(a,b) for a,b in zip(expected,actual))
    if type(expected) in (int,float):
        return type(actual) in (int,float) and math.isclose(expected,actual,abs_tol=.02)
    return str(expected).strip().casefold()==str(actual).strip().casefold()


def verify(expect,observed):
    if not expect:return []
    if not isinstance(expect,dict) or expect.keys()-{"contains","items","count","tables","images"}:
        raise ValueError("invalid expect keys")
    fails=[]
    if isinstance(expect.get("contains"),str):
        expect={**expect,"contains":[expect["contains"]]}
    for k in ("items","contains"):
        if k in expect and not isinstance(expect[k],list):raise ValueError(k+" needs an array")
    for s in expect.get("contains",[]):
        content=observed.get("text") or "\n".join(str(i.get("text","")) for i in observed.get("items",[]))
        if str(s) not in content:fails.append("missing text "+str(s)[:90])
    for shape in expect.get("items",[]):
        if not any(matching(shape,row) for row in observed.get("items",[])):
            fails.append("no matching object "+json.dumps(shape,ensure_ascii=False)[:220])
    for k,key in (("count","items"),("tables","tables"),("images","images")):
        if k in expect and len(observed.get(key,[]))!=expect[k]:fails.append(f"wrong {k}, expected {expect[k]}")
    return fails


class Workspace:
    def __init__(self,root,apps):
        self.root=root
        self.input=root/"inputs"
        self.out=root/"output"
        self.apps=set(apps)|{"data"}

    def listing(self):
        def files(d):
            return sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in OUTPUT_TYPES)
        return {"inputs":files(self.input),"outputs":files(self.out)}

    def execute(self,command):
        req=dict(command)
        action=req["action"]
        req.pop("expect",None)
        if action in NATIVE:
            if action.split("_")[0] not in self.apps:raise ValueError("app not enabled")
            return local_native(self.out,req)
        if action=="list":return None,self.listing()
        if action=="calc":return None,{"values":[arithmetic(expr) for expr in req["expressions"]]}
        if action not in {"publish","write_text","read","browse"}:raise ValueError("unknown action")
        if action in ("publish","browse") and "browser" not in self.apps:raise ValueError("browser not enabled")
        name=req["name"]
        path=safe_file(self.out,name,INPUT_TYPES)
        if action in ("read","browse"):
            generated=path.is_file()
            if not generated:path=safe_file(self.input,name,INPUT_TYPES)
            if not path.is_file():raise ValueError("file not found; inspect list")
            if path.suffix.lower() in (".html",".htm"):
                if action!="browse":raise ValueError("use browse for HTML")
                result=browse(path,generated)
            else:
                if action!="read":raise ValueError("use read for text")
                result={"text":path.read_text(encoding="utf-8-sig")}
            result.update(source="output" if generated else "input",sha256=sha(path))
            return name,result
        if (self.input/name).exists():raise ValueError("do not shadow an input file")
        deps={}
        if action=="publish":
            if path.suffix.lower() not in (".html",".htm"):raise ValueError("use .html")
            text,deps=publish(self.out,req)
        else:
            if path.suffix.lower() not in {".txt",".md",".json",".csv"}:raise ValueError("text extension required")
            text=req["text"]
            if not isinstance(text,str) or not text.strip():raise ValueError("non-empty text required")
            if path.suffix.lower()==".json":json.loads(text)
        if len(text.encode())>131072:raise ValueError("output exceeds 128 KiB")
        tmp=self.root/"text.tmp"
        tmp.write_text(text,encoding="utf8",newline="\n")
        tmp.replace(path)
        return name,{"files":[name],"dependencies":deps,"bytes":path.stat().st_size}
