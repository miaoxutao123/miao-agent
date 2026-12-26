"""Differential checks on explicitly reviewed, immutable local Go-port receipts."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import tempfile
from port20 import digest, oracle, TARGETS

RUST = """
fn main() {
    for line in std::io::stdin().lines() {
        let text = line.unwrap();
        let mut items = text.split_whitespace();
        let k = items.next().unwrap();
        let args: Vec<i64> = items.map(|n|n.parse().unwrap()).collect();
        let got = match (k, args.as_slice()) {
            ARMS
            _ => panic!("unknown test")
        };
        println!("{}",got);
    }
}
"""


def rust(code, cases, work):
    main = work/"port.rs"
    exe = work/("port.exe" if os.name=="nt" else "port")
    arms=[]
    for k in sorted({k for k,_,_ in cases}):
        names=TARGETS[k][0].split()
        arms.append('("'+k+'", ['+", ".join(names)+']) => '+k+"("+", ".join("*"+n for n in names)+"),")
    main.write_text(code+"\n"+RUST.replace("ARMS","\n".join(arms)),encoding="utf8")
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "PATH","SYSTEMROOT","USERPROFILE","RUSTUP_HOME","RUSTUP_TOOLCHAIN","CARGO_HOME","WINDIR","TEMP","TMP"}}
    run = subprocess.run(["rustc","--edition=2021","-C","opt-level=2",main,"-o",exe],cwd=work,
                         capture_output=True,text=True,timeout=90,env=env)
    if run.returncode:
        return dict(phase="compile",exit_code=run.returncode,diagnostic=run.stderr.replace(str(work),"<temp>")[:1200])
    tests = "".join(k+" "+" ".join(map(str,args))+"\n" for k,args,_ in cases)
    run = subprocess.run([exe],input=tests,cwd=work,env=env,capture_output=True,text=True,timeout=60)
    if run.returncode:
        return dict(phase="test",exit_code=run.returncode,diagnostic=run.stderr.replace(str(work),"<temp>")[:600])
    errors=Counter()
    examples={}
    for (k,args,want),actual in zip(cases,map(int,run.stdout.splitlines()),strict=True):
        if actual!=want:
            errors[k]+=1
            examples.setdefault(k,dict(inputs=args,want=want,actual=actual))
    return dict(phase="test",exit_code=int(bool(errors)),mismatches=errors,examples=examples)


def run(source, checksum, count):
    data=source.read_bytes()
    if digest(data)!=checksum:
        raise ValueError("reviewed receipt changed")
    packet=json.loads(data)
    names=[r["name"] for r in packet["samples"]]
    if not names or len(names)!=len(set(names)) or not set(names)<=TARGETS.keys():
        raise ValueError("missing or repeated function")
    body="\n\n".join(r["code"] for r in packet["samples"])
    for row in packet["samples"]:
        if digest(row["code"].encode())!=row["sha256"] or row["model"]!="qwen4":
            raise ValueError("model source changed")
    with tempfile.TemporaryDirectory(prefix="port20-") as wd:
        work=Path(wd).resolve()
        cases=[row for row in oracle(work,count) if row[0] in names]
        if packet["language"]=="Rust":
            run=rust(body,cases,work)
        elif packet["language"]=="Blood":
            from blood20 import verify
            checks="\n".join("assert "+k+"("+", ".join(map(str,args))+") == "+str(want)
                             for k,args,want in cases)
            run=verify(body,checks,work)
        else:
            raise ValueError("unknown language")
    return dict(schema="miao.port20.differential",language=packet["language"],receipt=digest(data),
                oracle_sha256=digest(json.dumps(cases).encode()),planned=Counter(k for k,_,_ in cases),
                passed=run["exit_code"]==0,result=run)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--receipt",type=Path,required=True)
    p.add_argument("--reviewed-sha256",required=True,help="only after line by line review, executes this exact local program")
    p.add_argument("--count",type=int,default=64)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    if args.output.exists() or args.count<1:
        p.error("use a new output file and positive random count")
    report=run(args.receipt,args.reviewed_sha256,args.count)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(report["language"],report["passed"],report["planned"],report["result"].get("diagnostic","")[:350])
    if not report["passed"]:
        raise SystemExit(1)
