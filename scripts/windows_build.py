"""Build the console-free Windows host and the offline, per-user setup EXE."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT/"desktop/tauri.conf.json").read_bytes())["version"]
BIN = ROOT/"bin"
OUT = ROOT/"dist"/("v"+VERSION)/"windows"
PORTABLE = ROOT/"dist"/f"miao-agent-{VERSION}-windows-x64.zip"
LAUNCHER = BIN/"Miao.exe"
INSTALLER = OUT/f"MiaoAgent-{VERSION}-Setup-x64.exe"


def build(target):
    setup = target == INSTALLER
    csc = Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.is_file() or not (ROOT/"desktop/assets/icon.ico").is_file():
        raise SystemExit("Install .NET Framework 4.8 and build desktop/build.py first.")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",VERSION):
        raise SystemExit("Use a stable three-part release version.")
    target.parent.mkdir(parents=True,exist_ok=True)
    digest = ""
    if setup:
        with zipfile.ZipFile(PORTABLE) as z:
            for item in ("Miao.exe","miao-app.exe","miao-gateway.exe","miao-tools.exe"):
                name = "miao-agent/" + ("" if item=="Miao.exe" else "bin/") + item
                if z.read(name)!=(BIN/item).read_bytes():
                    raise SystemExit("Package changed, repackage before building setup.")
        digest = hashlib.sha256(PORTABLE.read_bytes()).hexdigest()
    description = "MiaoAgent Setup" if setup else "MiaoAgent"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        source = Path(tmp)/"BuildInfo.cs"
        source.write_text(f'''using System.Reflection;
[assembly: AssemblyVersion("{VERSION}.0")]
[assembly: AssemblyFileVersion("{VERSION}.0")]
[assembly: AssemblyInformationalVersion("{VERSION}")]
[assembly: AssemblyTitle("{description}")]
[assembly: AssemblyProduct("MiaoAgent")]
[assembly: AssemblyCompany("miaoxutao123")]
internal static class BuildInfo {{
    internal const string Version = "{VERSION}";
    internal const string Digest = "{digest}";
}}
''',encoding="ascii")
        output = Path(tmp)/target.name
        args = [csc, "/nologo","/optimize+","/debug-","/codepage:65001","/target:winexe","/platform:x64",
                "/win32icon:"+str(ROOT/"desktop/assets/icon.ico"),"/win32manifest:"+str(ROOT/"windows/app.manifest"),
                "/r:System.Drawing.dll","/r:System.Windows.Forms.dll","/out:"+str(output)]
        if setup:
            args.extend(["/r:System.IO.Compression.dll","/r:System.IO.Compression.FileSystem.dll",
                         "/r:Microsoft.CSharp.dll","/resource:"+str(PORTABLE)+",Miao.Payload",ROOT/"windows/Installer.cs"])
        else:
            args.extend(["/r:System.Web.Extensions.dll",ROOT/"windows/Launcher.cs"])
        subprocess.run([*args,source],check=True,cwd=ROOT)
        output.replace(target)
    print("Built",target.name,target.stat().st_size,"bytes")


def sign(files, tool, thumbprint, timestamp):
    if not re.fullmatch(r'[A-Fa-f0-9]{40}',thumbprint):
        raise SystemExit("Expected a certificate thumbprint in CurrentUser/My")
    command = [tool,"sign","/sha1",thumbprint,"/fd","SHA256","/d","MiaoAgent "+VERSION]
    if timestamp:
        command += ["/tr",timestamp,"/td","SHA256"]
    # Sign a staged copy so a failure does not damage the current build.
    for file in files:
        with tempfile.TemporaryDirectory(dir=file.parent) as tmp:
            copy = Path(tmp)/file.name
            copy.write_bytes(file.read_bytes())
            subprocess.run([*command,copy],check=True,cwd=ROOT)
            copy.replace(file)
        print("Signed",file.name)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=["launcher","setup","sign-app","sign-setup"])
    cli.add_argument("--signtool",default="signtool.exe")
    cli.add_argument("--thumbprint")
    cli.add_argument("--timestamp",help="RFC 3161 time stamp URL")
    opt=cli.parse_args()
    if opt.action in ("launcher","setup"):
        build(LAUNCHER if opt.action=="launcher" else INSTALLER)
    else:
        if not opt.thumbprint:
            cli.error("Supply --thumbprint. No private-key files are read by this program.")
        files=[INSTALLER] if opt.action=="sign-setup" else [LAUNCHER,BIN/"miao-app.exe",BIN/"miao-tools.exe",BIN/"miao-gateway.exe"]
        sign(files,opt.signtool,opt.thumbprint,opt.timestamp)
