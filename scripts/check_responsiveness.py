"""Reproducible work-list profile. No workspace, provider key or external app is used."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"agentflow"))
from miao.rc_flow import Workflows


async def measure(folder):
    calls=Counter()

    class Counted(Workflows):
        def load(self, key):
            calls["read"]+=1
            return super().load(key)

    service=Counted(folder, SimpleNamespace(gateway=SimpleNamespace(project="strata")))
    total=0
    for n in range(50):
        key=f"{n:032x}"
        f=folder/key/"run.json"
        f.parent.mkdir()
        steps=[dict(tool="read",status="ok",note="Sample",model="fixture",observation={"text":"a"*10000})
               for _ in range(20)]
        f.write_text(json.dumps(dict(id=key,goal="sample task",status="completed",created=n,steps=steps)),
                     encoding="utf8")
        total+=f.stat().st_size
    async def query():
        t=perf_counter()
        watched=calls["read"]
        payload=await service.handle({"action":"list"})
        elapsed=(perf_counter()-t)*1000
        assert len(payload["runs"])==50 and not any("observation" in step for row in payload["runs"] for step in row["steps"])
        return elapsed,calls["read"]-watched
    first=await query()
    durations=[await query() for _ in range(7)]
    return dict(jobs=50,input_bytes=total,first_ms=round(first[0],2),
                median_ms=round(median(r[0] for r in durations),2),
                repeated_full_reads=sum(r[1] for r in durations),polls=len(durations))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    with TemporaryDirectory(prefix="miao-profile-") as tmp:
        result=asyncio.run(measure(Path(tmp)))
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(result,stream,indent=2)
    print(result)
