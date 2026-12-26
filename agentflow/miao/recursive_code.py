"""Run small Python ports in a new, disposable integration repository.

The orchestrator supplies contracts and tests. Proposals never supply commands,
paths, expected results or Git arguments. Only verified branches are merged.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .code_worker import header


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def graph(roots, deps):
    ordered, visiting = {}, set()

    def visit(key):
        if key in ordered:
            return
        if key in visiting or not re.fullmatch("[a-z_][a-z_0-9]*",key):
            raise ValueError("cycle or invalid task name")
        visiting.add(key)
        children = deps[key]
        if len(children)!=len(set(children)):
            raise ValueError("duplicate dependency")
        for child in children:
            visit(child)
        visiting.remove(key)
        ordered[key]=list(children)
    for key in roots:
        visit(key)
    return ordered


def environment():
    env = {k:v for k,v in os.environ.items() if k.upper() in (
        "SYSTEMROOT","WINDIR","PATH","TEMP","TMP","TMPDIR","PATHEXT","SYSTEMDRIVE","COMSPEC","LANG")}
    return env | {"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,"GIT_TERMINAL_PROMPT":"0"}


def verify(root, plan, cases, timeout=30):
    if not cases or not set(cases)<=plan.keys() or not all(cases.values()):
        raise ValueError("missing test evidence")
    cmd = [sys.executable,"-I","-S","-B","-X","utf8",str(Path(__file__).with_name("code_worker.py"))]
    payload = json.dumps(dict(root=str(root),plan=plan,cases=cases),ensure_ascii=False).encode()
    try:
        proc=subprocess.run(cmd,input=payload,env=environment(),capture_output=True,timeout=timeout,check=True)
    except subprocess.TimeoutExpired:
        return dict(checks=0,differences=0,diagnostic="execution timed out",compiled=False)
    return json.loads(proc.stdout)


def ok(report):
    return report["compiled"] and report["checks"]>0 and report["differences"]==0


def git(root,*args):
    command=["git","-c","user.name=Miao","-c","user.email=agent@example.invalid",
             "-c","core.autocrlf=false","-c","commit.gpgSign=false",*args]
    return subprocess.check_output(command,cwd=root,env=environment(),timeout=30,stderr=subprocess.PIPE).decode().strip()


def function_text(answer):
    block=re.search(r"```(?:python|py)?\s*\n(.*?)```",answer,re.S)
    return (block.group(1) if block else answer).strip()+"\n"


class CodingLoop:
    """A task's approved helpers are exposed only when their own verification succeeds."""
    def __init__(self, root, tasks, cases, *, target="build/port", revision=0):
        self.root,self.plan,self.cases,self.target=Path(root),graph(tasks,tasks),cases,target
        self.revision=revision
        self.steps=[]
        self.merges=[]
        self.passed={}
        self.records={name:dict(id=name,path=name+".py",status="pending",model="",depends_on=deps,
                    attempts=0,checks=0,diagnostic="",sha256="") for name,deps in self.plan.items()}
        if not self.plan.keys()<=cases.keys() or not all(cases.values()):
            raise ValueError("every task needs positive test coverage")
        self.root.mkdir(parents=True,exist_ok=False)
        git(root,"init","-q","-b","main")
        (self.root/"__init__.py").write_text('"""Verified Python port."""\n',encoding="utf8")
        git(root,"add","__init__.py")
        git(root,"commit","-qm","Start a clean port")
        self.base=git(root,"rev-parse","HEAD")

    def receipt(self, state, history):
        tasks=list(self.records.values())
        self.revision+=1
        return dict(state=state,revision=self.revision,target=self.target,commit=git(self.root,"rev-parse","HEAD"),
                    total=len(tasks),passed=len(self.passed),attempts=len(self.steps),
                    repairs=sum(max(0,t["attempts"]-1) for t in tasks),checks=sum(t["checks"] for t in tasks),
                    differences=sum(t.get("differences",0) for t in tasks),
                    tasks=[dict(t) for t in tasks],history=list(history))

    def run(self, propose, observe, save, *, attempts=3, split=None, screen=None):
        # Verified branches accumulate on a private integration branch. The caller
        # still holds the final independent test set and controls publication.
        def implement(name):
            if name in self.passed:
                return True
            deps = self.plan[name]
            task=self.records[name]
            if task["attempts"] or not all(implement(dep) for dep in deps):
                return False
            previous=""
            for number in range(1,attempts+1):
                branch=f"job/{name}-{number}"
                work=self.root.parent/f"candidate-{name}-{number}"
                git(self.root,"worktree","add","-q","-b",branch,str(work),"HEAD")
                path=work/task["path"]
                proposal=propose(name,deps,previous,task["diagnostic"],number)
                body=function_text(proposal["text"])
                path.write_text(header(deps,body)+body,encoding="utf8",newline="\n")
                plan=self.passed | {name:deps}
                result=verify(work,plan,{name:self.cases[name]})
                if screen and ok(result):
                    # Only the diagnostic category returns to the next prompt. No input or oracle value.
                    result=screen(work,plan,name,result)
                success=ok(result)
                observation=dict(id=name,attempt=number,sha256=digest(path),model=proposal["model"],
                                 **result)
                self.steps.append(observation)
                task.update(status="passed" if success else "failed",model=proposal["model"],attempts=number,
                            checks=result["checks"],differences=result["differences"],sha256=observation["sha256"])
                observe(proposal,success)
                if not success:
                    previous=body
                    task["diagnostic"]=result["diagnostic"]
                    save("running")
                    helper = split(name,result) if split and number<attempts else None
                    if helper and helper not in deps:
                        if helper not in self.cases:
                            raise ValueError("missing helper test contract")
                        expanded = self.plan | {name:[*deps,helper]}
                        if helper not in expanded:
                            expanded[helper]=[]
                        self.plan=graph(expanded,expanded)
                        self.records.setdefault(helper,dict(id=helper,path=helper+".py",status="pending",model="",
                             depends_on=[],attempts=0,checks=0,diagnostic="",sha256=""))
                        self.records={k:self.records[k] for k in self.plan}
                        deps=task["depends_on"]=self.plan[name]
                        if not implement(helper):
                            return False
                    continue
                git(work,"add","--",task["path"])
                git(work,"commit","-qm",f"Implement {name} ({task['model']})")
                commit=git(work,"rev-parse","HEAD")
                integrated=verify(work,plan,{k:self.cases[k] for k in plan})
                if not ok(integrated):
                    raise RuntimeError("combined branch regression")
                before=git(self.root,"rev-parse","HEAD")
                if before!=git(work,"rev-parse","HEAD^") or git(self.root,"status","--porcelain"):
                    raise RuntimeError("integration base changed")
                git(self.root,"merge","--no-ff","-qm","Verify and integrate "+name,commit)
                if digest(self.root/task["path"])!=observation["sha256"]:
                    raise RuntimeError("merged output changed")
                self.merges.append(dict(id=name,before=before,branch=commit,commit=git(self.root,"rev-parse","HEAD"),
                                        regression=integrated["checks"]))
                self.passed[name]=deps
                save("running")
                return True
            return False

        for key in list(self.plan):
            implement(key)
        return len(self.passed)==len(self.plan)
