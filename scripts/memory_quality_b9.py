"""Fixed, held-out query wordings against an in-memory synthetic owner corpus. No models or cloud."""
import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"agentflow"))
from miao.clients import encode
from miao.recall_b8 import Recall
from miao.store import Store

SUBJECTS=("海岸雷达","浮标平台","山林哨塔","阵风测站","科考船","气象卫星","传感器","地理底图")
FIELDS=("资产编号","值班负责人","归档日期","备用电源","校准周期","部署位置")
ASK=("请回忆{key}的{field}。","我想知道{field}，对象是{key}。","查找{key} {field}。")
UNKNOWN=("封装车间","桥面相机","交通灯具","绘图工具","月球探测器","雨林样地")
NOISE=("糖水怎么熬？","哪里适合观星？","如何导出发票？","周末去哪儿？","Should I learn music?","怎样种花？")


def challenge():
    # Reference keys are only used by the scorer after lookup returns.
    facts=[(subject+" "+field,subject+"的"+field+"为 REF"+str(i*100+j)+".")
           for i,subject in enumerate(SUBJECTS) for j,field in enumerate(FIELDS)]
    questions=[(ASK[(i+j)%len(ASK)].format(key=subject,field=field),subject+" "+field)
               for i,subject in enumerate(SUBJECTS) for j,field in enumerate(FIELDS)]
    questions.extend((f"{entity}的{field}是什么？",None) for entity,field in zip(UNKNOWN,FIELDS))
    questions.extend((q,None) for q in NOISE)
    return facts,questions


async def run(dataset=challenge):
    corpus,questions=dataset()
    engine=SimpleNamespace(gateway=SimpleNamespace(project="strata"))
    store=Store(":memory:",Path.cwd(),"strata")
    with closing(store.db):
        recall=Recall(store,None)
        async def request(action,**data):
            return await recall.handle(dict(action=action,**data),engine)
        for key,text in corpus:
            item=(await request("propose",key=key,text=text))["pending"][0]
            await request("accept",id=item["id"],previous_sha256=None)
        rows=[]
        for query,expected in questions:
            actual=await request("preview",query=query)
            keys=[r["key"] for r in actual["sources"]]
            rows.append(dict(query=query,expected=expected,keys=keys))
    positive=[r for r in rows if r["expected"]]
    negative=[r for r in rows if not r["expected"]]
    metric=dict(stored=len(corpus),questions=len(rows),positive=len(positive),
          first=sum(r["keys"][:1]==[r["expected"]] for r in positive),
          only_expected=sum(r["keys"]==[r["expected"]] for r in positive),
          negative=len(negative),false_recall=sum(bool(r["keys"]) for r in negative))
    return dict(schema="miao.memory-quality.b9",synthetic=True,models=[],mode="local lexical",
                benchmark_sha256=sha256(encode([corpus,questions]).encode()).hexdigest(),metric=metric,rows=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    result=asyncio.run(run())
    with args.output.open("x",encoding="utf8") as out:
        json.dump(result,out,indent=2,ensure_ascii=False)
    print(result["metric"])
