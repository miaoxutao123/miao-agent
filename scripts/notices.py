"""Audit the Windows build's offline notices. Read only explicit locks and verified package archives."""
from argparse import ArgumentParser
from collections import Counter
from email.parser import BytesParser
from hashlib import sha256, sha512
import base64
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tomllib
import zipfile

from portable import EMBED, DIGEST, NODE, NODE_DIGEST, verify

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"third_party"
MPL_ARCHIVE="MPL-2.0-SOURCES.zip"
LOCKS=("gateway/go.mod","gateway/go.sum","tools/Cargo.lock","desktop/Cargo.lock",
       "desktop/package-lock.json","lsp/package-lock.json","agentflow/windows-py314.lock")
LICENSE=re.compile(r"^(?:license|licence|notice|copyright|copying|unlicense|thirdpartynoticetext|thirdpartynotices|patents)(?:[^a-zA-Z]|$)",re.I)
FALLBACK={"alloc-stdlib":"alloc","convert_case":"convert-current","match_token":"html"}
EXTRA={"colorama":"BSD-3-Clause","markdown-it-py":"MIT","mdit-py-plugins":"MIT","mdurl":"MIT",
       "pathspec":"MPL-2.0","tree-sitter":"MIT"}


def check(value,problem):
    if not value:
        raise ValueError(problem)


def fingerprint(data):
    return sha256(data).hexdigest()


def as_text(data):
    return data.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n").strip()+"\n"


def read_json(path):
    return json.loads(path.read_bytes())


def format_json(data):
    return json.dumps(data,indent=2,ensure_ascii=False,sort_keys=True)+"\n"


def manifests():
    return {p:fingerprint(as_text((ROOT/p).read_bytes()).encode()) for p in LOCKS}


def externally_supplied():
    keys=read_json(OUT/"supplement.json")
    for item in keys.values():
        check(item["sha256"]==fingerprint(item["text"].encode()),"changed supplement")
    return keys


def tar_members(file):
    with tarfile.open(file,"r:gz") as arc:
        for item in arc:
            p=PurePosixPath(item.name)
            if item.isfile() and (LICENSE.match(p.name) or p.parts[1:]==("Cargo.toml",)):
                yield "/".join(p.parts[1:]),arc.extractfile(item).read()


class Audit:
    def __init__(self):
        self.sources=[]
        self.texts={}
        self.vendor=externally_supplied()

    def add(self,kind,name,version,license_id,url,files,**options):
        hashes={}
        for path,raw in sorted(files.items()):
            body=as_text(raw)
            key=fingerprint(body.encode())
            hashes[path]=key
            self.texts[key]=body
        check(hashes,f"unaccounted-for package {kind} {name} {version}")
        self.sources.append(dict(kind=kind,name=name,version=version,license=license_id,url=url,
                                 notices=hashes,**options))

    def python(self,cache):
        package=cache/EMBED
        verify(package,DIGEST)
        with zipfile.ZipFile(package) as z:
            self.add("python","CPython","3.14.6","PSF-2.0 + included notices",
                     "https://www.python.org/ftp/python/3.14.6/"+EMBED,{"LICENSE.txt":z.read("LICENSE.txt")},sha256=DIGEST)
        for row in (ROOT/"agentflow/windows-py314.lock").read_text(encoding="ascii").splitlines():
            nv,h=row.split(" --hash=sha256:")
            name,v=nv.split("==")
            archive,=(cache/"wheels314").glob(name.replace("-","_")+"-"+v+"-*.whl")
            verify(archive,h)
            with zipfile.ZipFile(archive) as z:
                info=BytesParser().parsebytes(z.read(next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))))
                files={n:z.read(n) for n in z.namelist() if not n.endswith("/") and
                       (".dist-info/licenses/" in n or LICENSE.match(PurePosixPath(n).name))}
                license_id=info.get("License-Expression") or info.get("License") or EXTRA.get(name.lower())
                check(license_id,name)
                self.add("wheel",name,v,license_id.strip(),f"https://pypi.org/project/{name}/{v}/#files",files,sha256=h)

    def node(self,cache):
        node=cache/(NODE+".zip")
        verify(node,NODE_DIGEST)
        with zipfile.ZipFile(node) as z:
            self.add("node","Node.js","24.18.0","MIT + included notices","https://nodejs.org/dist/v24.18.0/"+node.name,
                     {"LICENSE":z.read(NODE+"/LICENSE")},sha256=NODE_DIGEST)
        for group in ("desktop","lsp"):
            lock=read_json(ROOT/group/"package-lock.json")["packages"]
            for key,spec in lock.items():
                if not key or spec.get("dev"):continue
                name=key.removeprefix("node_modules/")
                version=spec["version"]
                if group=="lsp":
                    if name not in {"pyright","typescript","typescript-language-server"}:continue
                    archive=cache/f"{name}-{version}.tgz"
                    check(spec["integrity"]=="sha512-"+base64.b64encode(sha512(archive.read_bytes()).digest()).decode(),name)
                    files=dict(tar_members(archive))
                else:
                    base=ROOT/group/key
                    check(read_json(base/"package.json")["version"]==version,name)
                    files={p.name:p.read_bytes() for p in base.iterdir() if p.is_file() and LICENSE.match(p.name)}
                self.add("npm-"+group,name,version,spec.get("license","see text"),spec["resolved"],files,integrity=spec["integrity"])

    def go(self,cache):
        deps=subprocess.check_output([cache/"go/bin/go.exe","version","-m",ROOT/"bin/miao-gateway.exe"],text=True)
        version=deps.splitlines()[0].split()[-1]
        self.add("go","Go",version,"BSD-3-Clause","https://go.dev/dl/#"+version,
                 {"LICENSE":(cache/"go/LICENSE").read_bytes()})
        pins=set((ROOT/"gateway/go.sum").read_text().splitlines())
        for name,v,checksum in re.findall(r"\sdep\s+(\S+)\s+(\S+)\s+(h1:\S+)",deps):
            check(f"{name} {v} {checksum}" in pins,name)
            base=cache/"gopath/pkg/mod"/(name+"@"+v)
            files={p.relative_to(base).as_posix():p.read_bytes() for p in base.rglob("*")
                   if p.is_file() and LICENSE.match(p.name)}
            self.add("go-module",name,v,"see text",f"https://pkg.go.dev/{name}@{v}",files,integrity=checksum)

    def rust(self,toolchain,crates):
        version=toolchain.name.split("-")[0]
        root=toolchain/"share/doc/rust"
        report=(root/"COPYRIGHT-library.html").read_text(encoding="utf8")
        report=html.unescape(re.sub(r"<[^>]*>","",report))
        files={"COPYRIGHT-library (text)":report.encode()}
        for f in (root/"licenses").glob("*.txt"):
            if f.name in ("MIT.txt","Apache-2.0.txt","LLVM-exception.txt","Unicode-3.0.txt","GCC-exception-3.1.txt"):
                files[f.name]=f.read_bytes()
        self.add("rust","Rust standard library",version,"MIT OR Apache-2.0 + included notices",
                 "https://github.com/rust-lang/rust/tree/"+version+"/library",files)
        checksums={}
        targets={}
        for target in ("desktop","tools"):
            lock=tomllib.loads((ROOT/target/"Cargo.lock").read_text(encoding="utf8"))
            for pkg in lock["package"]:
                if "source" in pkg:
                    checksums[(pkg["name"],pkg["version"])]=pkg["checksum"]
            for edge in ("normal","normal,build"):
                cmd=["cargo","tree","--locked","--offline","--target","x86_64-pc-windows-gnu","--prefix","none",
                     "--format","{p}","-e",edge]
                tree=subprocess.check_output(cmd,cwd=ROOT/target,text=True,encoding="utf8")
                for name,v in re.findall(r"(?m)^(\S+) v(\S+)",tree):
                    if name in ("miao-app","miao-tools"):continue
                    scope=targets.setdefault((name,v),{})
                    if target not in scope:scope[target]=edge
        for (name,v),uses in sorted(targets.items()):
            h=checksums[(name,v)]
            archive=crates/(name+"-"+v+".crate")
            verify(archive,h)
            notices=dict(tar_members(archive))
            item=tomllib.loads(notices.pop("Cargo.toml").decode("utf8"))["package"]
            license_id=item.get("license",item.get("license-file"))
            if not notices:
                special=FALLBACK.get(name) or next((hint for prefix,hint in [
                    ("webview2-","webview"),("phf","phf"),("unic-","unic")] if name.startswith(prefix)),None)
                if special:
                    ref=self.vendor[special]
                    notices[ref["source"]]=ref["text"].encode()
                elif name in {"fxhash","mac"}:
                    notices["Apache-2.0"]=files["Apache-2.0.txt"]
                    notices["attribution"]=("Authors listed by upstream: "+", ".join(item.get("authors",[]))).encode()
                    if name=="fxhash":
                        notices["lib.rs"] = b"Copyright 2015 The Rust Project Developers."
                elif name=="selectors" and license_id=="MPL-2.0":
                    notices["MPL-2.0"]=next(body.encode() for body in self.texts.values() if body.startswith("Mozilla Public License Version 2.0"))
            self.add("crate",name,v,license_id,f"https://static.crates.io/crates/{name}/{name}-{v}.crate",
                     notices,sha256=h,targets=uses)
            if name=="webview2-com-sys":
                with tarfile.open(archive) as arc:
                    raw=arc.extractfile(f"{name}-{v}/x64/WebView2Loader.dll").read()
                    check(raw==(ROOT/"bin/WebView2Loader.dll").read_bytes(),"WebView2 loader changed")
                    check(b"1.0.3650.58" in arc.extractfile(f"{name}-{v}/CHANGELOG.md").read(),"review WebView2 SDK version")
                ref=self.vendor["web-sdk"]
                self.add("native","WebView2Loader.dll","1.0.3650.58","see Microsoft SDK notice",ref["source"],
                         {"LICENSE.txt":ref["text"].encode()},sha256=fingerprint(raw))

    def code_samples(self):
        ports=ROOT/"ports/native"
        self.add("port","Numerical samples adapted from Go","see NOTICE.txt","BSD-3-Clause","https://go.dev/LICENSE",
                 {s:(ports/s).read_bytes() for s in ["GO-LICENSE.txt","NOTICE.txt"]})
        folder=ROOT/"scripts/snapshots"
        refs="\n".join(p.read_text(encoding="utf8") for p in folder.glob("*.txt"))
        data=read_json(folder/"CORPUS19.txt")
        history=read_json(folder/"HISTORY20.txt")
        for archive in sorted(folder.glob("*.zip")):
            h=fingerprint(archive.read_bytes())
            check(h in refs,"unlisted snapshot digest "+archive.name)
            with zipfile.ZipFile(archive) as z:
                if archive.name=="corpus19.zip":
                    check(h==data["sha256"],"corpus changed")
                    for src in data["sources"]:
                        files={x:z.read(src["name"]+"/"+x) for x in src["licenses"]}
                        self.add("corpus",src["name"],src["version"],"see text","https://"+src["repo"].removeprefix("https://"),
                                 files,container=archive.name,sha256=h,upstream_sha256=src["sha256"])
                    continue
                files={n:z.read(n) for n in z.namelist() if LICENSE.match(PurePosixPath(n).name) and not n.endswith("/")}
                if archive.name.startswith("go-"):
                    line=next(s for s in refs.splitlines() if archive.name in s and h in s)
                    name,v=line.split()[0].split("@")
                    url=f"https://pkg.go.dev/{name}@{v}"
                else:
                    v=archive.stem
                    match=re.search(r"https://codeload.github.com/([^/\s]+/[^/\s]+)/zip/"+v,refs)
                    name=match[1] if match else next(row["repo"] for row in history.values() if v in repr(row))
                    url=f"https://github.com/{name}/tree/{v}"
                self.add("archive",name,v,"see text",url,files,container=archive.name,sha256=h)

    def render(self):
        rows=sorted(self.sources,key=lambda r:(r["kind"],r["name"].casefold(),r["version"]))
        block=[HEADER]
        for r in rows:
            keys=" ".join(dict.fromkeys(k[:16] for k in r["notices"].values()))
            block.extend([f'[{r["kind"]}] {r["name"]} {r["version"]}  ({r["license"]})',
                          "  "+r["url"],"  Text IDs  "+keys])
        block.append("\nLICENSE TEXTS AND ATTRIBUTIONS")
        for key,body in sorted(self.texts.items()):
            block.append("\n"+"-"*76+"\nTEXT "+key[:16]+"\n"+"-"*76+"\n"+body)
        text="\n".join(block)
        return text,format_json({"schema":"miao.third-party.v1","notice_sha256":fingerprint(text.encode()),
                       "locks":manifests(),"mpl_archive_sha256":fingerprint((OUT/MPL_ARCHIVE).read_bytes()),
                       "components":rows,"count":len(rows),"supplement_sha256":fingerprint((OUT/"supplement.json").read_bytes())})


HEADER="""MiaoAgent | Third-party notices
================================

This index covers the Windows build inputs and associated sample archives.
Some components are build dependencies or are used only in the source tree.
The source archive does not include the portable runtime. The component
list is intentionally broader than the code linked into an individual binary.

The MiaoAgent project's own terms, including restrictions on commercial use
or named entities, apply only to the project's original contributions.
Third-party code, data, names and notices remain under their own terms.
Nothing in those project-specific terms limits the use, redistribution,
modification or other rights granted in third-party works. No endorsement
by the named projects or their authors is implied. Licensor names are
attributions, not evidence of a network connection.

Source and redistribution
-------------------------

* inventory.json maps component names and versions to equal-text notices
  below and to upstream locations. Text IDs are prefixes of the SHA-256 of
  each normalized UTF-8 block. Some upstream declarations give a choice of
  licenses. Preserve any applicable additional notices.
* The unmodified source for each Mozilla Public License 2.0 crate is
  included in MPL-2.0-SOURCES.zip. The .crate files are original .tar.gz
  archives, each with its SHA-256 in the index. The corresponding
  static.crates.io URLs below point to these same releases. The certifi
  certificate source data and pathspec Python sources are included under
  runtime/Lib/site-packages in the portable package. See also the pinned
  PyPI source packages. For the MPL see https://mozilla.org/MPL/2.0/.
* AsyncSSH is supplied under Eclipse Public License 2.0. Its Python
  sources and original notices are included unchanged in the portable
  runtime. The same applies to pywin32's adodbapi sources under the GNU
  Lesser General Public License in that component. Recipients retain all
  rights under the original terms, including replacement and debugging.
* Rust entries follow the Windows GNU target dependency graph, including
  build dependencies. Some release archives omit a license file. For
  these we retain an upstream project notice or the applicable Apache
  or Mozilla license. The convert_case 0.4.0 archive declares MIT but
  did not include a separate notice. Its supplemental MIT notice comes
  from the project repository. See supplement.json for the sources.
* Native WebView2Loader.dll is supplied with the Windows binary and
  attributed separately from the Rust bindings. The WebView2 Runtime
  and Microsoft Visual C++ Runtime must be supplied on the host system.
  The portable archive excludes vcruntime140.dll and vcruntime140_1.dll.
* The CPython host search path is configured for MiaoAgent. The Python
  embed archive is repackaged, not offered as an unaltered distribution.
  The Node.js executable and its upstream license are carried under lsp/.
  The LSP packages retain their included notices.
* The unmodified source archives in scripts/snapshots, where included,
  have licenses inside each archive. The corpus19 subsets retain their
  upstream notices and source references. The accompanying TXT files
  in scripts/snapshots document the benchmark material and changes.
  See also ports/native/NOTICE.txt and ports/native/GO-LICENSE.txt.
* Model weights, MS Office, Blender, KiCad and third-party browser
  installations are not bundled. Their rights remain separate.

COMPONENTS
"""


def generate(cache):
    audit=Audit()
    audit.python(cache)
    audit.node(cache)
    audit.go(cache)
    toolchain=Path(os.environ["RUSTUP_HOME"])/"toolchains"/os.environ["RUSTUP_TOOLCHAIN"]
    crates=Path(os.environ.get("CARGO_HOME",Path.home()/".cargo"))/"registry/cache"
    registry,=crates.glob("index.crates.io-*")
    audit.rust(toolchain,registry)
    audit.code_samples()
    with zipfile.ZipFile(OUT/MPL_ARCHIVE,"w",compression=zipfile.ZIP_STORED) as archive:
        for row in audit.sources:
            if row["kind"]=="crate" and row["license"]=="MPL-2.0":
                leaf=f"{row['name']}-{row['version']}.crate"
                raw=(registry/leaf).read_bytes()
                check(fingerprint(raw)==row["sha256"],"changed crate")
                info=zipfile.ZipInfo(leaf)
                info.create_system=3
                info.external_attr=0o100644<<16
                archive.writestr(info,raw)
    text,inventory=audit.render()
    for target,data in (("THIRD_PARTY_NOTICES.txt",text),("inventory.json",inventory)):
        check(not re.search(r"(?i)\b[A-Z]:[\\/]|[\\/]users[\\/]|\.codex[\\/]|\ufffd",data),"unwanted path or encoding: "+target)
        (OUT/target).write_text(data,encoding="utf8",newline="\n")


def check_output():
    data=read_json(OUT/"inventory.json")
    check(data["schema"]=="miao.third-party.v1" and len(data["components"])==data["count"],"bad inventory")
    externally_supplied()
    check(data["locks"]==manifests(),"dependency lock changed, regenerate notices")
    check(data["mpl_archive_sha256"]==fingerprint((OUT/MPL_ARCHIVE).read_bytes()),"MPL source archive changed")
    expected={f"{r['name']}-{r['version']}.crate":r["sha256"] for r in data["components"]
              if r["kind"]=="crate" and r["license"]=="MPL-2.0"}
    with zipfile.ZipFile(OUT/MPL_ARCHIVE) as z:
        check(len(expected)==len(z.namelist()) and
              {k:fingerprint(z.read(k)) for k in z.namelist()}==expected,"incorrect MPL sources")
    check(fingerprint((OUT/"supplement.json").read_bytes())==data["supplement_sha256"],"supplement changed")
    raw=(OUT/"THIRD_PARTY_NOTICES.txt").read_bytes()
    check(fingerprint(raw)==data["notice_sha256"],"notices changed")
    ids=re.findall(rb"(?m)^TEXT ([a-f0-9]{16})$",raw)
    needed={key[:16].encode() for row in data["components"] for key in row["notices"].values()}
    check(len(ids)==len(needed) and set(ids)==needed,"missing license reference")
    check(all(row["notices"] for row in data["components"]),"missing notice")
    marker=b"\n"+b"-"*76+b"\nTEXT "
    blocks=raw.split(marker)[1:]
    actual=set()
    for block in blocks:
        heading,rule,body=block.split(b"\n",2)
        code=fingerprint(body.strip(b"\n")+b"\n")
        check(rule==b"-"*76 and heading==code[:16].encode(),"notice text does not match ID")
        actual.add(code)
    check(actual=={h for r in data["components"] for h in r["notices"].values()},"wrong text checksums")
    for p in (ROOT/"scripts/snapshots").glob("*.zip"):
        expected={r["sha256"] for r in data["components"] if r.get("container")==p.name}
        check(expected=={fingerprint(p.read_bytes())},"changed sample "+p.name)
    print(data["count"],"components,",len(ids),"unique texts",dict(Counter(r["kind"] for r in data["components"])))


def check_package(path):
    with zipfile.ZipFile(path) as archive:
        files=set(archive.namelist())
        prefix="miao-agent/"
        for leaf in ("THIRD_PARTY_NOTICES.txt","inventory.json","supplement.json",MPL_ARCHIVE):
            check(archive.read(prefix+"third_party/"+leaf)==(OUT/leaf).read_bytes(),"missing or stale "+leaf)
        if prefix+"runtime/python.exe" in files:
            check(not any(PurePosixPath(f).name.lower() in ("vcruntime140.dll","vcruntime140_1.dll")
                          for f in files),"VC runtime exclusion failed")
            for leaf in ("runtime/LICENSE.txt","lsp/LICENSE","lsp/node_modules/pyright/LICENSE.txt",
                         "lsp/node_modules/typescript/LICENSE.txt","lsp/node_modules/typescript/ThirdPartyNoticeText.txt",
                         "lsp/node_modules/typescript-language-server/LICENSE"):
                check(prefix+leaf in files,"missing "+leaf)
            for row in read_json(OUT/"inventory.json")["components"]:
                if row["kind"]=="wheel":
                    for leaf,h in row["notices"].items():
                        payload=archive.read(prefix+"runtime/Lib/site-packages/"+leaf)
                        check(fingerprint(as_text(payload).encode())==h,"wheel notice changed "+leaf)
                if row["kind"]=="native":
                    check(fingerprint(archive.read(prefix+"bin/"+row["name"]))==row["sha256"],"loader changed")
    print("PASS package notices",path.name)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--generate",type=Path,metavar="BUILD_CACHE")
    p.add_argument("--package",type=Path,action="append",default=[])
    a=p.parse_args()
    if a.generate:generate(a.generate.resolve(strict=True))
    check_output()
    for z in a.package:check_package(z)
