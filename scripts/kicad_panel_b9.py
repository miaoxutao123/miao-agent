"""Validate the synthetic B9 panel in KiCad CLI. Mechanical comparison only."""
import argparse
from hashlib import sha256
import json
from math import dist
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_chain(folder):
    def load(name):
        return json.loads((folder / (name + ".json")).read_bytes())

    office, browser, solid = map(load, ("office", "browser", "engineering"))
    code = browser["proof"]["observed"]
    require(office["code"] == code == solid["code"] == "PANEL-120x80-P90x50-T4", "wrong panel code")
    require(browser["passed"] and browser["proof"]["field_verified"] and browser["proof"]["preview_verified"],
            "browser receipt failed")
    width, height, pitch_x, pitch_y, thickness = office["mm"]
    require(office["mm"] == [120, 80, 90, 50, 4] and solid["extents_mm"] == [width, height, thickness],
            "different panel dimensions")
    diameter = solid["diameter_mm"]
    require(office["diameter_mm"] == diameter == 6 and solid["manifold"] and solid["reopened"], "invalid solid")
    centres = sorted(map(tuple, solid["centres_mm"]))
    require(centres == sorted((x, y) for x in (-pitch_x / 2, pitch_x / 2) for y in (-pitch_y / 2, pitch_y / 2)),
            "wrong hole pitch")
    ox, oy = (sum(row) / 4 for row in zip(*office["centres_mm"]))
    require(sorted((x - ox, y - oy) for x, y in office["centres_mm"]) == centres, "Visio hole mismatch")
    stl = folder / "Panel.stl"
    require(digest(stl) == solid["sha256"]["Panel.stl"], "stale STL")
    data = stl.read_bytes()
    require(len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0], "bad STL length")
    vertices = {r[i:i+3] for r in struct.iter_unpack("<12fH", data[84:]) for i in (3, 6, 9)}
    require([round(max(v) - min(v), 4) for v in zip(*vertices)] == solid["extents_mm"], "STL extents")
    for centre in centres:
        for z in (-thickness/2, thickness/2):
            ring = {(x,y) for x,y,vz in vertices if vz == z and abs(dist((x,y), centre) - diameter/2) < 0.0001}
            require(len(ring) == solid["vertices_per_ring"] == 96, "STL ring differs")
    return code, width, height, thickness, diameter, sorted((x+width/2, height/2-y) for x,y in centres)


def board(code,w,h,t,d,holes):
    marks=[]
    for x,y in holes:
        marks.append(f""" (pad "" np_thru_hole circle (at {x} {y}) (size {d} {d}) (drill {d}) (layers "*.Cu" "*.Mask"))
 (fp_circle (center {x} {y}) (end {x+d/2} {y}) (stroke (width 0.20) (type solid)) (fill none) (layer "Dwgs.User"))
 (fp_line (start {x-4.5} {y}) (end {x+4.5} {y}) (stroke (width 0.10) (type solid)) (layer "Dwgs.User"))
 (fp_line (start {x} {y-4.5}) (end {x} {y+4.5}) (stroke (width 0.10) (type solid)) (layer "Dwgs.User"))""")
    return f"""(kicad_pcb (version 20240108) (generator "MiaoAgent")
 (general (thickness {t}))
 (paper "A4")
 (title_block (title "{code}") (comment 1 "Mechanical fit check only - not for production"))
 (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user "b.silkscreen")
 (37 "F.SilkS" user "f.silkscreen") (38 "B.Mask" user) (39 "F.Mask" user)
 (40 "Dwgs.User" user "User.Drawings") (44 "Edge.Cuts" user))
 (setup (stackup
     (layer "F.Cu" (type "copper") (thickness 0))
     (layer "dielectric 1" (type "core") (thickness {t}))
     (layer "B.Cu" (type "copper") (thickness 0))))
 (net 0 "")
 (gr_rect (start 0 0) (end {w} {h}) (stroke (width 0.3) (type solid)) (fill none) (layer "Edge.Cuts"))
 (gr_text "{code}" (at {w/2} {h/2-6}) (layer "Dwgs.User") (effects (font (size 2.5 2.5) (thickness 0.40))))
 (gr_text "{w:g} x {h:g} x {t:g} mm    /    4 x NPTH D{d:g}" (at {w/2} {h/2}) (layer "Dwgs.User") (effects (font (size 1.6 1.6) (thickness 0.23))))
 (gr_text "MECHANICAL FIT ONLY  -  NOT FOR PRODUCTION" (at {w/2} {h/2+6}) (layer "Dwgs.User") (effects (font (size 1.25 1.25) (thickness 0.17))))
 (footprint "PanelMount" (layer "F.Cu") (at 0 0)
 (attr board_only exclude_from_pos_files exclude_from_bom)
 {chr(10).join(marks)})
)
"""


def export(folder, output, cli):
    geometry = read_chain(folder)
    code,w,h,t,d,holes = geometry
    (output/"Panel.kicad_pcb").write_text(board(*geometry),encoding="utf8")
    with tempfile.TemporaryDirectory(dir=output) as cache:
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","PATH","TEMP","TMP","APPDATA","LOCALAPPDATA","USERPROFILE","PROGRAMFILES"}}
        env["KICAD_CONFIG_HOME"]=cache

        def run(*args):
            r=subprocess.run([cli,*args],env=env,stdin=subprocess.DEVNULL,cwd=output,
                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=90)
            if r.returncode: raise RuntimeError(f"KiCad {args[0:3]} failed ({r.returncode})")
            return r.stdout.decode("utf8","replace")

        version=run("version").splitlines()[-1].strip()
        require(re.fullmatch(r"10\.\d+\.\d+",version),"require KiCad 10.x")
        run("pcb","drc","--format","json","-o","drc.json","Panel.kicad_pcb")
        run("pcb","export","svg","--layers","Edge.Cuts,Dwgs.User","--mode-single","--page-size-mode","2",
            "--exclude-drawing-sheet","--black-and-white","-o","Panel.svg","Panel.kicad_pcb")
        run("pcb","export","drill","--format","excellon","--excellon-units","mm","-o",".","Panel.kicad_pcb")
        run("pcb","export","step","--board-only","--user-origin",f"{w/2:g}x{h/2:g}mm","-o","Panel.step","Panel.kicad_pcb")
    return version, geometry


def validate(output,version,geometry):
    code,w,h,t,d,holes=geometry
    drc=json.loads((output/"drc.json").read_bytes())
    require(drc["kicad_version"]==version and not drc["violations"] and not drc["unconnected_items"],"DRC failed")
    plot=ElementTree.parse(output/"Panel.svg").getroot()
    circles=sorted(tuple(float(v.attrib[key]) for key in ("cx","cy","r")) for v in plot.findall(".//{*}circle"))
    require(set(circles)=={(x,y,d/2) for x,y in holes},"SVG holes")
    outline=plot.find(".//{*}path").attrib["d"]
    corners=re.findall(r"(-?\d+\.\d+),(-?\d+\.\d+)",outline)
    require({tuple(map(float,p)) for p in corners}=={(x,y) for x in (0,w) for y in (0,h)} and
            outline.strip().endswith("Z"),"SVG outline")
    drill=(output/"Panel.drl").read_text(encoding="utf8")
    positions=sorted((float(x),-float(y)) for x,y in re.findall(r"^X([\d.-]+)Y([\d.-]+)",drill,re.M))
    tools=re.findall(r"^T\d+C([\d.]+)",drill,re.M)
    require("METRIC" in drill and "NonPlated,NPTH" in drill and list(map(float,tools))==[d] and
            positions==holes,"drill file mismatch")
    step=(output/"Panel.step").read_text(encoding="utf8")
    points={key:tuple(map(float,coords.split(","))) for key,coords in
            re.findall(r"#(\d+) = CARTESIAN_POINT\('',\(([^)]+)\)\)",step)}
    axes=dict(re.findall(r"#(\d+) = AXIS2_PLACEMENT_3D\('',#(\d+),",step))
    faces=[(kind,points[axes[ref]],float(radius)) for kind,ref,radius in
           re.findall(r"(CIRCLE|CYLINDRICAL_SURFACE)\('',#(\d+),([\d.]+)\)",step)]
    centres=sorted((x-w/2,h/2-y) for x,y in holes)
    require(all(r==d/2 for _,_,r in faces) and
            sorted(pt[:2] for kind,pt,r in faces if kind=="CYLINDRICAL_SURFACE")==centres,"STEP radii")
    require(sorted(pt for kind,pt,r in faces if kind=="CIRCLE")==
            sorted((x,y,z) for x,y in centres for z in (0,t)),"STEP hole centres or depth")
    require(all((x,y,z) in points.values() for x in (-w/2,w/2) for y in (-h/2,h/2) for z in (0,t)),
            "STEP outline")
    return dict(schema="miao.kicad.b9",app="KiCad CLI",version=version,code=code,mechanical_only=True,
                extents_mm=[w,h,t],centres_mm=centres,board_top_left_mm=positions,diameter_mm=d,
                npth_count=len(positions),step_cylinders=4,svg_outline=True,drc_errors=0,drc_warnings=0,
                unconnected=0,stl_matched=True,passed=True)


def build(folder,output,cli):
    files=["Panel.kicad_pcb","Panel.svg","Panel.step","Panel.drl","drc.json"]
    output.mkdir(parents=True,exist_ok=True)
    require(not any((output/f).exists() for f in files+["kicad.json"]), "use fresh output names")
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work=Path(tmp)
        version,geometry=export(folder,work,cli)
        report=validate(work,version,geometry)
        report["sha256"]={f:digest(work/f) for f in files}
        report["input_sha256"]={f:digest(folder/f) for f in ["Panel.stl","office.json","browser.json","engineering.json"]}
        (work/"kicad.json").write_text(json.dumps(report,indent=2),encoding="utf8")
        for f in files+["kicad.json"]:
            raw=(work/f).read_bytes()
            require(not re.search(rb"(?i)(?<![a-z])[a-z]:[\\/]|[/\\]users[/\\]",raw),"absolute path in output")
        for f in files+["kicad.json"]:
            with (output/f).open("xb") as stream:
                stream.write((work/f).read_bytes())
    print("PASS KiCad",version,"outline, four 6 mm NPTH, DRC, full 4 mm thickness, STEP and STL")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,default=ROOT/".runtime/b9-chain")
    p.add_argument("--output",type=Path,default=ROOT/".runtime/b9-kicad")
    p.add_argument("--cli",type=Path,default=Path(os.environ.get("LOCALAPPDATA","."))/"Programs/KiCad/10.0/bin/kicad-cli.exe")
    args=p.parse_args()
    build(args.folder.resolve(),args.output.resolve(),args.cli.resolve(strict=True))
