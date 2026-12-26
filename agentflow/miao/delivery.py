"""Owner-controlled coding receipts and tool-free proposals via the local gateway."""
import re

from .adaptive_route import observations, select
from .store import Conflict, uid


def validate(data):
    tasks = data["tasks"]
    if data["state"] not in ("running","failed","merged") or not isinstance(tasks,list) or not tasks:
        raise ValueError("invalid delivery")
    if type(data["revision"]) is not int or data["revision"] < 1:
        raise ValueError("invalid delivery revision")
    seen, passed = set(), set()
    counts = dict(total=len(tasks), passed=0, attempts=0, checks=0, repairs=0)
    for task in tasks:
        name = task["id"]
        if (not re.fullmatch(r"[a-z_][a-z0-9_]*", name) or name in seen or task["path"] != name+".py"
                or task["status"] not in ("pending","failed","passed") or not isinstance(task["model"],str)
                or not isinstance(task["diagnostic"],str) or not isinstance(task["depends_on"],list)
                or not seen.issuperset(task["depends_on"])):
            raise ValueError("invalid task or dependency order")
        seen.add(name)
        for key in ("attempts","checks"):
            if type(task[key]) is not int or task[key]<0:
                raise ValueError("invalid task count")
            counts[key] += task[key]
        counts["repairs"] += max(0,task["attempts"]-1)
        if task["status"] == "passed":
            if (not passed.issuperset(task["depends_on"]) or not task["attempts"] or not task["checks"]
                    or not re.fullmatch("[0-9a-f]{64}",task["sha256"])):
                raise ValueError("missing verified task evidence")
            passed.add(name)
            counts["passed"] += 1
    if any(type(data[k]) is not int or data[k]!=n for k,n in counts.items()):
        raise ValueError("task counts do not match")
    if type(data["differences"]) is not int or not 0 <= data["differences"] <= data["checks"]:
        raise ValueError("invalid differences")
    if data["state"]=="merged" and (passed!=seen or data["differences"] or
            not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}",data["commit"])):
        raise ValueError("merge requires passing verification and commit")
    if not isinstance(data["history"], list) or list(observations(data["history"]))!=data["history"]:
        raise ValueError("invalid observations")
    # A single successful planning proposal may precede the function attempts.
    if len(data["history"])>counts["attempts"]+1 or sum(h["ok"] for h in data["history"])>counts["passed"]+1:
        raise ValueError("excess observations")


async def propose(engine, learning, data):
    """The caller supplies a prompt, never a path. No context or tools are appended."""
    prompt = data["prompt"]
    if not isinstance(prompt,str) or not prompt.strip() or not isinstance(data["task"],dict):
        raise ValueError("expected a task and prompt")
    synthetic = data.get("synthetic",False)
    request = uid()
    catalog = await engine.gateway.info("models")
    decision = select(data["task"],catalog,learning.view("")["history"],synthetic=synthetic,
                      remaining=data.get("remaining",0),tokens=(len(prompt.encode()) + 128,2048))
    name = decision["model"]
    messages = [{"role":"system","content":"Generate only the requested artifact. No tools, no explanations."},
                {"role":"user","content":prompt}]
    async with engine.generation_lock:
        measure = await engine.gateway.measure(request,"model:"+name,messages,[])
        if measure.get("model") != name:
            raise Conflict("proposal route changed")
        if measure["input_tokens"] + measure["max_output_tokens"] > measure["window_tokens"]:
            raise Conflict("proposal exceeds model window")
        msg, model, usage = await engine.gateway.generate(request,"model:"+name,messages,tools=[])
    if model != name or msg.get("tool_calls"):
        raise Conflict("unexpected proposal response")
    return decision | {"request":request,"text":msg["content"],"usage":usage,
                       "via_proxy":catalog[name].get("via_proxy",False)}
