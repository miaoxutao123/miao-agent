"""Create and independently read a fixed, non-production Visio engineering fixture."""
from argparse import ArgumentParser
from pathlib import Path
from contextlib import contextmanager
from hashlib import sha256
import json
import re
import zipfile


@contextmanager
def instance():
    import win32com.client
    app=win32com.client.DispatchEx("Visio.InvisibleApp")
    if app.Documents.Count:
        raise RuntimeError("requires a dedicated Visio instance")
    app.AlertResponse=2
    try:
        yield app
    finally:
        app.Quit()


def draw(app,path):
    doc=app.Documents.Add("")
    try:
        page=doc.Pages.Item(1)
        page.NameU="PANEL"
        page.PageSheet.CellsU("PageWidth").FormulaU="270 mm"
        page.PageSheet.CellsU("PageHeight").FormulaU="175 mm"
        def shape(kind,x,y,w,h,stroke="RGB(28,74,74)",fill=None):
            fn={"line":page.DrawLine,"rect":page.DrawRectangle,"hole":page.DrawOval}[kind]
            s=fn(x/25.4,y/25.4,(x+w)/25.4,(y+h)/25.4)
            def setcell(k,v):s.CellsU(k).FormulaU=v
            if stroke:
                setcell("LineColor",stroke)
                setcell("LineWeight","0.30 mm")
            else:
                setcell("LinePattern","0")
            if kind!="line":
                setcell("FillPattern","1" if fill else "0")
                if fill:setcell("FillForegnd",fill)
            return s
        def label(x,y,w,h,text,pt=10,color="RGB(28,74,74)"):
            s=shape("rect",x,y,w,h,None)
            s.Text=text
            s.CellsU("Char.Size").FormulaU=str(pt)+" pt"
            s.CellsU("Char.Color").FormulaU=color
            s.CellsU("Para.HorzAlign").FormulaU="1"
            return s
        green="RGB(24,75,72)"
        rust="RGB(169,65,28)"
        faint="RGB(106,149,146)"
        shape("rect",6,6,258,163)
        shape("rect",6,148,258,21,green,green)
        label(8,149,154,19,"MIAO    /    PANEL     A–09",18,"RGB(255,255,255)")
        label(188,149,74,19,"DESIGN STUDY   ·   01",10,"RGB(236,248,246)")
        s=shape("rect",37,41,120,80,green,"RGB(224,240,237)")
        s.NameU="Body"
        for i,(x,y) in enumerate([(52,56),(142,56),(142,106),(52,106)]):
            h=shape("hole",x-3,y-3,6,6,rust,"RGB(255,255,255)")
            h.NameU="Bore"+str(i)
            shape("line",x-5,y,10,0,faint)
            shape("line",x,y-5,0,10,faint)
        label(65,77,64,8,"4 × Ø6   THRU",12,rust)
        for a,b,y,t in [(37,157,132,"120"),(52,142,29,"90")]:
            shape("line",a,y,b-a,0)
            for x in (a,b):
                shape("line",x,y-3,0,6)
                shape("line",x-1,y-1,2,2)
            label((a+b)/2-13,y+1,26,7,t)
        for y0,y1,x,t in [(41,121,24,"80"),(56,106,171,"50")]:
            shape("line",x,y0,0,y1-y0)
            for y in (y0,y1):
                shape("line",x-3,y,6,0)
                shape("line",x-1,y-1,2,2)
            label(x-18 if x<100 else x+2,77,16,8,t)
        shape("line",190,18,0,119,faint)
        for y,txt in [(125,"MOUNTING PLATE"),(103,"120 × 80 mm"),(91,"PITCH   90 × 50 mm"),(63,"HOLES   4 × Ø6 mm"),(35,"SCALE   1 : 1")]:
            label(193,y,68,9,txt,10)
        label(193,77,68,9,"THICKNESS   4 mm",10,rust).NameU="Depth"
        label(15,8,165,10,"DIMENSIONS IN MILLIMETRES    /    VERIFICATION SAMPLE",8)
        doc.SaveAs(str(path))
    finally:
        doc.Saved=True
        doc.Close()


def anonymize(path):
    # Strip the local Office profile from this generated file before the independent readback.
    stage=path.with_suffix(".sanitized.vsdx")
    with zipfile.ZipFile(path) as src,zipfile.ZipFile(stage,"x") as dst:
        for f in src.infolist():
            data=src.read(f)
            if f.filename=="docProps/core.xml":
                data=re.sub(rb"(<(?:dc:creator|cp:lastModifiedBy)>)[^<]*",rb"\g<1>MiaoAgent",data)
            dst.writestr(f,data)
    stage.replace(path)


def read(app,path):
    doc=app.Documents.OpenEx(str(path),2)
    try:
        page=doc.Pages.Item(1)
        def mm(item,field):return round(page.Shapes.ItemU(item).CellsU(field).Result("mm"),4)
        width,height=[mm("Body",f) for f in ("Width","Height")]
        points=[[mm(f"Bore{i}",axis) for axis in ("PinX","PinY")] for i in range(4)]
        xs,ys=zip(*points)
        px,py=max(xs)-min(xs),max(ys)-min(ys)
        depth=int(re.fullmatch(r"THICKNESS\s+(\d+) mm",page.Shapes.ItemU("Depth").Text.strip())[1])
        if len(set(points[i][0] for i in range(4)))!=2 or len(set(ys))!=2 or len(set(map(tuple,points)))!=4:
            raise ValueError("invalid bore layout")
        if any(mm(f"Bore{i}",axis)!=6 for i in range(4) for axis in ("Width","Height")):
            raise ValueError("wrong bore size")
        if any(abs(sum(vals)/4-mm("Body",field))>.001 for vals,field in [(xs,"PinX"),(ys,"PinY")]):
            raise ValueError("bore alignment")
        code=f"PANEL-{width:g}x{height:g}-P{px:g}x{py:g}-T{depth}"
        return dict(model="Visio",version=app.Version,code=code,mm=[width,height,px,py,depth],
                    diameter_mm=6,centres_mm=points,sha256=sha256(path.read_bytes()).hexdigest())
    finally:
        doc.Close()


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    folder=p.parse_args().out.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/"Panel.vsdx"
    if path.exists() or (folder/"office.json").exists():p.error("use a fresh folder")
    with instance() as visio:
        draw(visio,path)
    anonymize(path)
    with instance() as visio:
        receipt=read(visio,path)
    (folder/"office.json").write_text(json.dumps(receipt,indent=2),encoding="utf8")
    print(receipt["model"],receipt["version"],receipt["code"])
