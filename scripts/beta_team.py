"""Tool-free four-model routing on a closed set of synthetic interval inputs. Empty workspace."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from coding_check import project
from providers import CLOUD


# Only literals, enumerated comparison operators, and tiny bounded integers reach project/propose.
SOL="gpt-6.2-sol"
KIMI="k3.2-flash"
TERRA="gpt-6.1-terra"
OPTIONS=(">=",">","<","<=")
DESIGN=('A synthetic interval library splits membership [start,end) across two functions. '
        'Select the checks to combine using logical AND. Select one id for the lower and one for the upper '
        'bound from the closed list 0:x>=start 1:x>start 2:x<end 3:x<=end. Return JSON [lower_id,upper_id].')
EXAMPLES=('Generate a test for the synthetic interval [start,end). Return JSON [start,end] with two '
          'positive integers between 1 and 50, where end-start is at least 3.')
SYSTEM="Generate only the requested artifact. No tools, no explanations."


def ints(response,n,small,large):
    if not isinstance(response,list) or len(response)!=n or not all(type(v) is int and small<=v<=large for v in response):
        raise ValueError("invalid bounded vector")
    return response


def run(api, report):
    catalog=api("models")
    assert catalog["qwen4"]["local_strata"] and all(catalog[m]["via_proxy"] for m in (SOL,TERRA))
    def ask(lane, model, prompt):
        result=api("project/propose",{"task":{"lane":lane},"synthetic":True,"remaining":150000,"prompt":prompt})
        assert result["model"]==model and (model not in (SOL,TERRA) or result["via_proxy"])
        report["calls"].append(dict(role=lane,model=model,via_proxy=result["via_proxy"],id=result["request"],
            usage=result["usage"],prompt=prompt,sha256=sha256(prompt.encode()).hexdigest()))
        print(lane,model,flush=True)
        return json.loads(result["text"].strip().removeprefix("```json").removesuffix("```"))

    left,right=ints(ask("design",SOL,DESIGN),2,0,3)
    lo,hi=ints(ask("examples",KIMI,EXAMPLES),2,1,50)
    if left not in (0,1) or right not in (2,3) or hi-lo<3:
        raise ValueError("invalid task")
    xs=[lo-1,lo,lo+1,hi-1,hi,hi+1]
    rule=f"x {OPTIONS[left]} {lo} and x {OPTIONS[right]} {hi}"
    values=ints(ask("read","qwen4",f"Evaluate {rule} on {xs}. Return only a JSON array of six integers, "
                    "1 when true and 0 otherwise."),6,0,1)
    vote=ints(ask("review",TERRA,f"Independently audit the synthetic membership rule {rule} for [{lo},{hi}). "
                  f"Check its samples {xs} => {values}. Return JSON [rule_ok,samples_ok] as 0 or 1 integers."),2,0,1)
    expected=[int(lo<=x<hi) for x in xs]
    report.update(bounds=[lo,hi],plan=[left,right],inputs=xs,values=values,vote=vote,expected=expected,
                  passed=vote==[1,1] and values==expected and [left,right]==[0,2])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    opts=parser.parse_args()
    if not __debug__ or opts.output.exists():
        parser.error("require non-optimized Python and fresh output")
    assert json.loads(CLOUD.read_bytes())["openai_proxy"]=="http://127.0.0.1:10808"
    report=dict(schema="miao.synthetic-interval.beta1",openai_proxy="127.0.0.1:10808",system=SYSTEM,
                workspace_files=0,tools=[],calls=[],passed=False)
    with tempfile.TemporaryDirectory(prefix="miao-interval-") as tmp:
        base=Path(tmp)
        (base/"repo").mkdir()
        with project(base,cloud=True) as api:
            try:
                run(api,report)
            finally:
                report["spent_micros"]=api("usage")["spent_micros"]
                opts.output.write_text(json.dumps(report,indent=2),encoding="utf8")
    if not report["passed"]:
        raise SystemExit("synthetic comparison failed")


if __name__=="__main__":
    main()
