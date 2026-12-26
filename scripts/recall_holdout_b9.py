"""Independent small query set authored after the initial ranking tuning. No model or live data."""
import argparse
import asyncio
import json
from pathlib import Path

from memory_quality_b9 import run


def independent():
    rows=[
        ("支架样件材质","支架样件使用阳极氧化铝。","样件的支架是用什么材料做的？"),
        ("面板图纸版本","面板图纸当前为修订版 R14。","查一下面板图纸的修订版本。"),
        ("支架图纸版本","支架图纸当前为修订版 R16。","我想查支架的图纸版本。"),
        ("面板厚度","面板板厚四毫米。","这次面板有多厚？"),
        ("面板孔间距","面板水平方向孔距是九十毫米。","安装面板横向孔距是多少？"),
        ("校核负责人","结构计算的复核由陆岚负责。","谁来复核结构计算？"),
        ("文档导出","说明文档按约定导出 PDF。","请回忆说明文档导出的格式。"),
        ("演示投影比例","路演时的投影画幅采用十六比九。","路演投影应该选什么比例？"),
        ("台架冷却液","台架冷却液使用去离子水。","试验台架用什么冷却液？"),
        ("项目时区","所有交接时间均以上海为准。","项目交接用哪个时区？"),
        ("图纸线宽","轮廓线宽为零点五毫米。","工程制图的轮廓线要多宽？"),
        ("外壳配色","样机外壳选择深蓝色。","样机的壳子是什么颜色？"),
        ("archive retention","Keep archived drawings for ninety days.","How long do we keep the archived drawings?"),
        ("browser profile","Open browser tests in a temporary profile.","Where are browser tests run?"),
        ("drawing units","Mechanical drawings are dimensioned in millimetres.","What units are used for mechanical drawings?"),
        ("release branch","The release branch is stable-green.","Which release branch should I use?")]
    absent=["变速箱图纸版本是什么？","管路厚度是多少？","电机的冷却液是什么？","支架的安装扭矩多大？",
            "验收报价什么时候付？","星期四有几场会？","Which archive encryption format did we choose?","Who handles invoices?"]
    return [(k,v) for k,v,_ in rows],[(q,k) for k,_,q in rows]+[(q,None) for q in absent]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=asyncio.run(run(independent))
    with a.output.open("x",encoding="utf8") as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
    print(result["metric"])
