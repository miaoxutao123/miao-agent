"""Real Chromium DOM readback of isolated static documents. Never run input scripts."""
import base64
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .rc_files import safe_file


def browser():
    local=Path(os.environ.get("LOCALAPPDATA","."))/"ms-playwright"
    paths=[*sorted(local.glob("chromium-*/chrome-win*/chrome.exe"),reverse=True)]
    for key in ("ProgramFiles(x86)","ProgramFiles","LOCALAPPDATA"):
        base=Path(os.environ.get(key,"."))
        paths.extend([base/"Microsoft/Edge/Application/msedge.exe",base/"Google/Chrome/Application/chrome.exe"])
    return next((p for p in paths if p.is_absolute() and p.is_file()),None)


class Static(HTMLParser):
    tags=set("div article p br main footer header aside section h1 h2 h3 h4 h5 h6 hr pre code span strong b u i em ul ol dl dt dd li table tbody caption thead tfoot tr th td figure figcaption".split())
    def __init__(self,folder):
        super().__init__()
        self.folder=folder
        self.skip=0
        self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","head","template","iframe","noscript"):
            self.skip+=1
        if self.skip:return
        if tag in self.tags:
            self.parts.append(f"<{tag}>")
        elif tag=="img" and self.folder is not None:
            # Only locally generated and already selected raster/vector previews.
            src=dict(attrs).get("src","")
            p=safe_file(self.folder,src,{".png",".svg"})
            mime="image/png" if src.endswith(".png") else "image/svg+xml"
            if p.stat().st_size>8*1024*1024:raise ValueError("preview too large")
            encoded=base64.b64encode(p.read_bytes()).decode()
            self.parts.append(f'<img alt="{html.escape(src)}" src="data:{mime};base64,{encoded}">')

    def handle_endtag(self,tag):
        if tag in ("script","style","head","template","iframe","noscript"):
            self.skip=max(0,self.skip-1)
        elif tag in self.tags and not self.skip:
            self.parts.append(f"</{tag}>")

    def handle_data(self,data):
        if not self.skip:self.parts.append(html.escape(data))


STYLE="""*{box-sizing:border-box}body{color:#233c37;background:#fafbf9;font:16px/1.7 'Segoe UI','Microsoft YaHei UI',sans-serif;margin:36px auto;padding:0 4%;max-width:1040px}h1{font-size:30px;border-top:6px solid #276653;padding-top:22px}h2{font-size:21px}table{width:100%;border-collapse:collapse;background:white;margin:18px 0}th,td{padding:8px 12px;text-align:left;border-bottom:1px solid #d4e1dc;overflow-wrap:anywhere}th{background:#e1eee8}p{white-space:pre-wrap}figure{margin:12px 0}img{max-width:100%;max-height:65vh}"""
PROBE="""addEventListener('load',()=>{
const result={text:document.body.innerText.trim(),tables:Array.from(document.querySelectorAll('table'),t=>Array.from(t.rows,r=>Array.from(r.cells,c=>c.innerText.trim()))),images:Array.from(document.images,i=>({file:i.alt,loaded:i.naturalWidth>0})),overflow:document.documentElement.scrollWidth>innerWidth};
const out=document.createElement('pre');out.id='receipt';out.textContent=JSON.stringify(result);document.body.replaceChildren(out);
})"""


def browse(path,generated):
    exe=browser()
    if not exe:raise ValueError("Chromium, Chrome or Edge unavailable")
    parser=Static(path.parent if generated else None)
    parser.feed(path.read_text(encoding="utf-8-sig"))
    parser.close()
    with tempfile.TemporaryDirectory(prefix="miao-browser-") as tmp:
        root=Path(tmp)
        doc=root/"document.html"
        doc.write_text(f"""<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'nonce-bWlhb0FnZW50'">
<style>{STYLE}</style><body>{"".join(parser.parts)}<script nonce="bWlhb0FnZW50">{PROBE}</script></body>""",encoding="utf8")
        env={k:v for k,v in os.environ.items() if k.upper() in
             {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","LOCALAPPDATA","APPDATA","PROGRAMFILES","PROGRAMFILES(X86)"}}
        proc=subprocess.run([exe,"--headless","--disable-gpu","--no-first-run","--no-default-browser-check",
            "--disable-background-networking","--disable-extensions","--user-data-dir="+str(root/"profile"),
            "--window-size=1280,760","--dump-dom",doc.as_uri()],stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=40,cwd=root,env=env)
        match=re.search(r'<pre id="receipt">(.*?)</pre>',proc.stdout.decode("utf8","replace"),re.S)
        if not match or proc.returncode:raise ValueError("browser did not return document state")
        result=json.loads(html.unescape(match[1]))
    if not result["text"] and not result["images"]:raise ValueError("empty browser result")
    if not all(img["loaded"] for img in result["images"]):raise ValueError("broken preview image")
    return dict(browser=exe.name,**result)
