"""Go standard library differential lab. Generate proposals locally, review separately, then verify."""
import argparse
import asyncio
import calendar
import hashlib
import json
from pathlib import Path
import random
import re
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"agentflow"))

# Public API contract, source locations. No expected outputs or reference vectors reach the model.
TARGETS = {
    "rgb_ycc": ("r g b","image/color/ycbcr.go", ("RGBToYCbCr",),
                "将 8 位 RGB 输入转换为 YCbCr，保留 Go 的定点舍入和饱和规则。返回 Y*65536+Cb*256+Cr。"),
    "ycc_rgb": ("y cb cr","image/color/ycbcr.go", ("YCbCrToRGB",),
                "将 8 位 YCbCr 转换为 RGB，严格保持调整量和饱和规则。返回 R*65536+G*256+B。"),
    "intersection_area": ("a b c d e f g h","image/geom.go",("Rect","(r Rectangle) Intersect","(r Rectangle) Empty"),
                "矩形一的对角为 (a,b),(c,d)，矩形二为 (e,f),(g,h)。按 Rect 各自规范化，返回交集面积，空集为零。坐标绝对值不超过一百万。"),
    "year_day": ("year month day","time/time.go", ("(t Time) YearDay","daysBefore","isLeap"),
                "输入为 1 到 9999 年的合法公历年月日。求该日在本年的一基序号，注意闰年和世纪年。"),
}

ORACLE = """package main
import ("bufio"; "os"; "fmt"; "image"; "image/color"; "time")
func main() {
    input := bufio.NewReader(os.Stdin)
    output := bufio.NewWriter(os.Stdout)
    defer output.Flush()
    for {
        var key string
        if _, err:=fmt.Fscan(input, &key); err!=nil { return }
        switch key {
        case "rgb_ycc", "ycc_rgb":
            var a,b,c uint8
            fmt.Fscan(input,&a,&b,&c)
            if key=="rgb_ycc" {a,b,c=color.RGBToYCbCr(a,b,c)} else {a,b,c=color.YCbCrToRGB(a,b,c)}
            fmt.Fprintln(output,int(a)*65536+int(b)*256+int(c))
        case "intersection_area":
            var a,b,c,d,e,f,g,h int
            fmt.Fscan(input,&a,&b,&c,&d,&e,&f,&g,&h)
            r:=image.Rect(a,b,c,d).Intersect(image.Rect(e,f,g,h))
            fmt.Fprintln(output,r.Dx()*r.Dy())
        case "year_day":
            var y,m,d int
            fmt.Fscan(input,&y,&m,&d)
            fmt.Fprintln(output,time.Date(y,time.Month(m),d,0,0,0,0,time.UTC).YearDay())
        default: panic(key)
        }
    }
}
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def merge(initial, *revisions):
    """Select entire model submissions only, retaining the original order and request IDs."""
    rows = {r["name"]: r for r in initial["samples"]}
    if set(rows) != TARGETS.keys() or len(rows) != len(initial["samples"]):
        raise ValueError("incomplete initial port")
    for revision in revisions:
        if any(initial[k] != revision[k] for k in ("schema", "language", "source")):
            raise ValueError("incompatible port")
        for row in revision["samples"]:
            prior = rows[row["name"]]
            if not row["retry"] or prior["source_sha256"] != row["source_sha256"]:
                raise ValueError("not a revision of the same source")
            rows[row["name"]] = row
    return initial | {"samples":list(rows.values())}


def go_info():
    goroot = Path(subprocess.check_output(["go","env","GOROOT"],text=True).strip())
    root = goroot/"src"
    files = [p for p in root.rglob("*.go") if p.is_file()]
    return root, dict(version=(goroot/"VERSION").read_text().splitlines()[0],
                      files=len(files), lines=sum(p.read_bytes().count(b"\n") for p in files))


def extract(root, path, symbols):
    source = (root/path).read_text(encoding="utf8")
    result = []
    for symbol in symbols:
        index = source.index("\nfunc "+symbol+"(")
        block = source[index+1:source.index("\n}",index)+2]
        result.append("\n".join(line for line in block.splitlines() if not line.strip().startswith("//")))
    return "\n".join(result)


def requests(language, name, block, *, lesson="", code="", diagnostic=""):
    args, _, _, spec = TARGETS[name]
    prefix = "pub fn "+name+"("+", ".join(a+": i64" for a in args.split())+") -> i64"
    brief = ("使用 "+language+" 原生重新实现一个纯数值函数，不要自动转译。不要外部库、文件、命令、导入、宏、递归或注释。"
             "只写这个函数，不要主函数、测试、辅助函数和 markdown。全部中间量用有符号 64 位整数。"
             "用简单的整数算术及 if 条件表达式处理边界。请按目标语言优先级正确加括号。")
    msg = [{"role":"system","content":brief},
           {"role":"user","content":f"签名必须是 {prefix} 。\n{spec}\nGo 公开实现供理解：\n{block}"}]
    if code:
        msg += [{"role":"assistant","content":code},
                {"role":"user","content":f"工具反馈：{diagnostic}\n{lesson}\n据此修正原函数，仍只返回完整函数。"}]
    elif lesson:
        msg[1]["content"] += "\n"+lesson
    return msg


async def generate(gateway, output, language, names, lesson, previous):
    root, source = go_info()
    report = dict(schema="miao.port20.proposals",language=language,source=source,samples=[])
    for name in names:
        _, path, symbols, _ = TARGETS[name]
        block = extract(root,path,symbols)
        previous_sample = previous.get(name,{})
        messages = requests(language,name,block,lesson=lesson,**previous_sample)
        request = secrets.token_hex(16)
        msg, model, usage = await gateway.generate(request,"model:qwen4",messages,tools=[])
        if model != "qwen4" or msg.get("tool_calls"):
            raise ValueError("unrequested provider or tools")
        code = msg["content"].strip()
        fence = re.fullmatch(r"```[^\n]*\n(.*)\n```",code,re.S)
        if fence:
            code = fence[1]
        report["samples"].append(dict(name=name,model=model,request_id=request,usage=usage,
            source=path, source_sha256=digest(block.encode()), prompt_sha256=digest(json.dumps(messages).encode()),
            lesson=bool(lesson),retry=bool(previous_sample),code=code,sha256=digest(code.encode())))
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(language,name,len(code),flush=True)


def vectors(name,n):
    rng = random.Random("020."+name)
    if name in ("rgb_ycc", "ycc_rgb"):
        from itertools import product
        edges = list(product((0,128,255),repeat=3)) + [(1,2,3),(127,128,129),(254,253,252)]
        return edges+[tuple(rng.randrange(256) for _ in range(3)) for _ in range(n)]
    if name=="intersection_area":
        edges = [(0,0,1,1,1,0,2,2),(1,1,-1,-1,1,1,0,0),(1,3,4,3,1,1,5,6),
                 (-1000000,-1000000,1000000,1000000)*2,(0,0,0,0,0,0,0,0)]
        return edges+[tuple(rng.randint(-9,9) for _ in range(8)) for _ in range(n)]
    rows = [(y,2,29 if calendar.isleap(y) else 28) for y in (1,4,100,400,1582,1900,2000,2100,2400,9999)]
    rows += [(y,m,d) for y in (1900,2000) for m,d in ((1,1),(3,1),(12,31))]
    for _ in range(n):
        year,month=rng.randint(1,9999),rng.randint(1,12)
        rows.append((year,month,rng.randint(1,calendar.monthrange(year,month)[1])))
    return rows


def oracle(folder, n):
    data = [(key, row) for key in TARGETS for row in vectors(key,n)]
    code = folder/"main.go"
    code.write_text(ORACLE,encoding="utf8")
    inputs = "".join(key+" "+" ".join(map(str,row))+"\n" for key,row in data)
    answer = subprocess.check_output(["go","run",code],input=inputs,text=True,cwd=folder,timeout=90)
    return [(k,a,int(y)) for (k,a),y in zip(data,answer.splitlines(),strict=True)]


if __name__=="__main__":
    from corpus19 import local
    from functools import partial
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--language",choices=["Rust","Blood"],required=True)
    cli.add_argument("--case",action="append",choices=TARGETS)
    cli.add_argument("--lesson",type=Path,help="local language notes only")
    cli.add_argument("--feedback",type=Path,help="reviewed {name: {code, diagnostic}} without private tests")
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    if args.output.exists():
        cli.error("choose a fresh receipt")
    lesson=args.lesson.read_text(encoding="utf8") if args.lesson else ""
    previous=json.loads(args.feedback.read_bytes()) if args.feedback else {}
    op=partial(generate,language=args.language,names=args.case or list(TARGETS),lesson=lesson,previous=previous)
    asyncio.run(local(args.output,run=op))
