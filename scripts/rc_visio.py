"""Visio COM adapter. Only called on files generated in the managed application workspace."""
import re
if __package__:
    from .office_panel_b9 import anonymize, instance
else:
    from office_panel_b9 import anonymize, instance


def rgb(color):
    return "RGB(%d,%d,%d)" % tuple(bytes.fromhex(color[1:]))


def draw(app,path,items):
    doc=app.Documents.Add("")
    try:
        page=doc.Pages.Item(1)
        half_x,half_y=40,30
        for row in items:
            x,y=row["x"],row["y"]
            w,h=(row.get(k,row.get("d",0)) for k in ("w","h"))
            half_x=max(half_x,abs(x)+w/2+10,abs(row.get("x2",0))+10)
            half_y=max(half_y,abs(y)+h/2+10,abs(row.get("y2",0))+10)
        page.PageSheet.CellsU("PageWidth").FormulaU=f"{half_x*2:.5f} mm"
        page.PageSheet.CellsU("PageHeight").FormulaU=f"{half_y*2:.5f} mm"
        for row in items:
            kind=row["kind"]
            x,y=row["x"]+half_x,row["y"]+half_y
            if kind=="line":
                obj=page.DrawLine(x/25.4,y/25.4,(row["x2"]+half_x)/25.4,(row["y2"]+half_y)/25.4)
            else:
                w,h=(row.get(k,row.get("d")) for k in ("w","h"))
                fn=page.DrawOval if kind=="circle" else page.DrawRectangle
                obj=fn((x-w/2)/25.4,(y-h/2)/25.4,(x+w/2)/25.4,(y+h/2)/25.4)
            obj.NameU=row["id"]
            if obj.NameU!=row["id"]:
                raise ValueError("Visio reserved the supplied name. Use a different id.")
            if kind=="label":
                obj.CellsU("LinePattern").FormulaU="0"
                obj.CellsU("FillPattern").FormulaU="0"
            else:
                obj.CellsU("LineWeight").FormulaU="0.28 mm"
                obj.CellsU("LineColor").FormulaU=rgb(row["color"] if kind=="line" else "#305D60")
                if kind!="line":
                    obj.CellsU("FillPattern").FormulaU="1"
                    obj.CellsU("FillForegnd").FormulaU=rgb(row["color"])
            if row.get("text"):
                obj.Text=row["text"]
                color=row["color"] if kind=="label" else "#172A30"
                if kind in ("circle","rect") and sum(bytes.fromhex(row["color"][1:]))<365:
                    color="#FFFFFF"
                obj.CellsU("Char.Color").FormulaU=rgb(color)
                obj.CellsU("Char.Size").FormulaU=f"{row['size']} pt"
                obj.CellsU("Para.HorzAlign").FormulaU="1"
                obj.CellsU("VerticalAlign").FormulaU="1"
                for margin in ("Left","Right","Bottom","Top"):
                    obj.CellsU(margin+"Margin").FormulaU="0 mm"
        doc.SaveAs(str(path))
    finally:
        doc.Saved=True
        doc.Close()
    anonymize(path)


def color(shape,field):
    value=shape.CellsU(field).FormulaU
    match=re.fullmatch(r"RGB\((\d+),\s*(\d+),\s*(\d+)\)",value,re.I)
    if not match:
        raise ValueError("unexpected color encoding")
    return "#%02X%02X%02X"%tuple(map(int,match.groups()))


def inspect(app,path,preview):
    doc=app.Documents.OpenEx(str(path),2)
    try:
        page=doc.Pages.Item(1)
        ox=page.PageSheet.CellsU("PageWidth").Result("mm")/2
        oy=page.PageSheet.CellsU("PageHeight").Result("mm")/2
        measured=[]
        for index in range(1,page.Shapes.Count+1):
            obj=page.Shapes.Item(index)
            def mm(k,offset=0):
                return round(obj.CellsU(k).Result("mm")-offset,4)
            row=dict(id=obj.NameU)
            if obj.OneD:
                row.update(kind="line",x=mm("BeginX",ox),y=mm("BeginY",oy),x2=mm("EndX",ox),y2=mm("EndY",oy))
                row["color"]=color(obj,"LineColor")
            else:
                row.update(x=mm("PinX",ox),y=mm("PinY",oy))
                if obj.CellsU("LinePattern").ResultIU==0:
                    row.update(kind="label",color=color(obj,"Char.Color"),w=mm("Width"),h=mm("Height"))
                else:
                    row["color"]=color(obj,"FillForegnd")
                    if obj.RowType(10,1)==143:
                        row.update(kind="circle",d=mm("Width"))
                    else:
                        row.update(kind="rect",w=mm("Width"),h=mm("Height"))
            if obj.Text:
                row.update(text=obj.Text.replace("\r\n","\n").replace("\r","\n"),
                           size=round(obj.CellsU("Char.Size").Result("pt"),3))
            measured.append(row)
        if preview:
            page.Export(str(path.with_suffix(".svg")))
        return dict(app="Visio",version=app.Version,units="mm",origin="page center",
                    page_mm=[round(2*ox,4),round(2*oy,4)],items=measured,reopened=True)
    finally:
        doc.Close()


def process(spec,folder):
    path=folder/(spec["name"]+".vsdx")
    with instance() as app:
        if spec["write"]:
            draw(app,path,spec["items"])
        return inspect(app,path,spec["preview"])
