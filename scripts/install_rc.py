"""Offline per-user, side-by-side deployment. Only an explicit run starts installed code."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?")
PACKAGE = re.compile(r"miao-agent-(.+)-windows-x64\.zip")
REQUIRED = {"desktop/tauri.conf.json", "desktop/package.json", "scripts/studio.py",
            "scripts/install_rc.py", "agentflow/miao/server.py", "Miao.cmd", "Miao-Install.cmd",
            "runtime/python.exe", "bin/miao-app.exe", "bin/miao-tools.exe",
            "bin/miao-gateway.exe", "bin/WebView2Loader.dll"}
PROFILE_KEYS = {"MIAO_STRATA_KEY","MIAO_OPENAI_KEY","MIAO_KIMI_KEY","MIAO_GEMINI_KEY","MIAO_PIEXIAN_KEY","ANYSEARCH_API_KEY"}
FORMAT = "miao.install.v1"


def require(ok,message):
    if not ok:
        raise ValueError(message)


def order(version):
    match = VERSION.fullmatch(version)
    require(match, "invalid version")
    major,minor,patch,stage,build = match.groups()
    return (int(major),int(minor),int(patch),("alpha","beta","rc",None).index(stage),int(build or 0))


def local(path):
    return not path.is_symlink() and not (hasattr(path,"is_junction") and path.is_junction())


@contextmanager
def lock(path):
    with path.open("a+b") as stream:
        try:
            if os.name=="nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("application or installer busy, close it before switching") from exc
        yield


def state(root):
    manifest = root/"installation.json"
    if not manifest.exists():
        return {"schema":FORMAT,"active":None,"previous":None,"versions":{}}
    value = json.loads(manifest.read_bytes())
    require(value["schema"]==FORMAT,"not a managed installation")
    for v in value["versions"]:
        order(v)
    for key in ("active","previous"):
        if value[key] is not None:
            require(value[key] in value["versions"],"unknown release")
    return value


def write_atomic(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        Path(f.name).replace(path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def release(root,version):
    order(version)
    folder = root/"releases"/version
    require(folder.resolve()==folder, "release path cannot be redirected")
    return folder


def idle(root,info,held):
    # Managed launchers register before releasing the manager lock. A child
    # launched by the workspace hub also holds its own state lock.
    for path in root.glob(".running-*.lock"):
        held.enter_context(lock(path))
    if info["active"]:
        current = release(root,info["active"])
        require(current.is_dir(), "active version missing")
        data = current/".runtime"
        require(local(data),"redirected state directory")
        for path in data.glob("*/instance.lock"):
            require(local(path.parent) and local(path),"redirected workspace lock")
            held.enter_context(lock(path))


def snapshot(src,dst):
    # Do not follow state links into projects, credentials or another disk.
    def walk_error(exc):
        raise exc
    for folder,dirs,files in os.walk(src,onerror=walk_error):
        target = dst/Path(folder).relative_to(src)
        target.mkdir()
        for name in dirs+files:
            require(local(Path(folder)/name), "link in private state, use an offline manual backup")
        for name in files:
            if name!="instance.lock":
                shutil.copy2(Path(folder)/name,target/name)


def unpack(archive,stage):
    # Validate all members before creating files. The hash comes from an
    # independent trusted channel, never from a checksum inside the archive.
    entries = {}
    seen = set()
    total = 0
    for member in archive.infolist():
        name = member.filename
        require(name==member.orig_filename and name.startswith("miao-agent/") and "\\" not in name,
                "wrong package root or noncanonical path")
        leaf = name[len("miao-agent/"):]
        parts = leaf.split("/")
        require(all(p and p not in (".","..") and not p.endswith((" ","."))
                    and not re.search(r'[:*?"<>|\x00-\x1f]',p)
                    and not re.fullmatch(r"(CON|AUX|PRN|NUL|COM\d|LPT\d)(\..*)?",p,re.I)
                    and not p.casefold().startswith(".env") and p.casefold()!=".runtime"
                    for p in parts), "unsafe package path or private file")
        require(leaf.casefold() not in seen and stat.S_IFMT(member.external_attr>>16) in (0,stat.S_IFREG),
                "duplicate or non-regular package entry")
        total += member.file_size
        require(total <= 2*1024**3 and len(entries)<50000,"package exceeds size limits")
        seen.add(leaf.casefold())
        entries[leaf] = member
    require(REQUIRED <= entries.keys(),"not an installable Windows portable package")
    for leaf,member in entries.items():
        dest=stage/leaf
        dest.parent.mkdir(parents=True,exist_ok=True)
        with archive.open(member) as src,dest.open("xb") as dst:
            shutil.copyfileobj(src,dst)
    versions = [json.loads((stage/"desktop"/name).read_bytes())["version"]
                for name in ("package.json","tauri.conf.json")]
    require(versions[0]==versions[1],"conflicting version metadata")
    order(versions[0])
    return versions[0]


def launcher(version,action):
    # Only the validated semantic version is interpolated here.
    py = f'%~dp0releases\\{version}\\runtime\\python.exe'
    manager = f'%~dp0releases\\{version}\\scripts\\install_rc.py'
    return ('@echo off\r\nsetlocal\r\n'
            f'"{py}" -I -B -X utf8 "{manager}" --root "%~dp0." {action}%*\r\n').encode("ascii")


def switch(root,info,version):
    target=release(root,version)
    require(all((target/file).is_file() for file in REQUIRED),"installed version is incomplete")
    info["previous"],info["active"]=info["active"],version
    write_atomic(root/"installation.json",(json.dumps(info,indent=2)+"\n").encode())
    return info


def install(root,archive,expected):
    from zipfile import ZipFile
    root=Path(root).resolve()
    require(re.fullmatch("[0-9a-fA-F]{64}",expected),"supply a trusted SHA-256")
    with Path(archive).open("rb") as incoming:
        actual=hashlib.file_digest(incoming,"sha256").hexdigest()
        require(actual==expected.lower(),"SHA-256 mismatch")
        root.mkdir(parents=True,exist_ok=True)
        with ExitStack() as held:
            held.enter_context(lock(root/".install.lock"))
            info=state(root)
            if not info["active"]:
                require(not any(p.name!=".install.lock" for p in root.iterdir()),"choose a new empty installation root")
            idle(root,info,held)
            stage=Path(held.enter_context(tempfile.TemporaryDirectory(dir=root,prefix=".stage-")))
            incoming.seek(0)
            with ZipFile(incoming) as package:
                version=unpack(package,stage)
            dest=release(root,version)
            if version==info["active"] and info["versions"][version]==actual:
                if (stage/"Miao.exe").is_file() and not (root/"Miao.exe").exists():
                    write_atomic(root/"Miao.exe",(stage/"Miao.exe").read_bytes())
                return info
            require(not dest.exists() and version not in info["versions"],"release exists, no overwrite")
            if info["active"]:
                require(order(version)>order(info["active"]),"update must be newer")
                src=release(root,info["active"])/".runtime"
                if src.exists():
                    snapshot(src,stage/".runtime")
            dest.parent.mkdir(exist_ok=True)
            # On Windows recently extracted executables can keep the directory
            # busy for a moment. Retry the same rename, never overwrite a release.
            for retry in range(8):
                try:
                    stage.rename(dest)
                    break
                except PermissionError as exc:
                    if retry==7 or getattr(exc,"winerror",None) not in (5,32) or dest.exists():
                        if not info["active"] and not any(dest.parent.iterdir()):
                            dest.parent.rmdir()
                        raise
                    time.sleep(.05*2**retry)
            (root/"config").mkdir(exist_ok=True)
            (root/"workspace").mkdir(exist_ok=True)
            info["versions"][version]=actual
            if not info["active"]:
                write_atomic(root/"Miao.cmd",launcher(version,"run -- "))
                write_atomic(root/"Miao-Install.cmd",launcher(version,""))
            # The native, version-aware launcher is optional in packages before 1.1.
            if (dest/"Miao.exe").is_file():
                write_atomic(root/"Miao.exe",(dest/"Miao.exe").read_bytes())
            return switch(root,info,version)


def rollback(root):
    root=Path(root).resolve()
    with ExitStack() as held:
        held.enter_context(lock(root/".install.lock"))
        info=state(root)
        require(info["previous"],"no previous version")
        idle(root,info,held)
        return switch(root,info,info["previous"])


def available(root,folder):
    current=state(root)["active"]
    found=[]
    for path in folder.iterdir():
        hit=PACKAGE.fullmatch(path.name)
        if not hit or not VERSION.fullmatch(hit[1]) or not path.is_file() or not local(path):
            continue
        if not current or order(hit[1])>order(current):
            found.append({"version":hit[1],"file":path.name})
    return sorted(found,key=lambda r:order(r["version"]),reverse=True)


def managed_root(base):
    """Recognize only the active release of this installation, never the project directory."""
    if base.parent.name.lower() != "releases" or not VERSION.fullmatch(base.name):
        return None
    root = base.parent.parent
    manifest = root / "installation.json"
    if not manifest.is_file():
        return None
    require(local(manifest) and state(root)["active"] == base.name and release(root,base.name) == base,
            "not the active local installation")
    return root


def load_profile(root, env, keys=PROFILE_KEYS):
    dotenv = root / "config" / ".env"
    require(local(dotenv.parent) and local(dotenv), "redirected application configuration")
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in keys:
                env.setdefault(key.strip(), value.strip().strip("'\""))


def run(root,args):
    # The private marker is held throughout the launcher lifetime.
    marker=root/f".running-{os.getpid()}.lock"
    with ExitStack() as held:
        with lock(root/".install.lock"):
            current=state(root)["active"]
            require(current, "install a portable release first")
            base=release(root,current)
            held.callback(marker.unlink,missing_ok=True)
            held.enter_context(lock(marker))
        args=list(args)
        if args[:1]==["--"]:
            args=args[1:]
        require(not any(v.startswith("--state") for v in args),"the managed launcher uses version-local state")
        if not any(v.split("=",1)[0] in ("--workspace","--recent","--offline") for v in args):
            args.extend(["--workspace",str(root/"workspace")])
        env=os.environ.copy()
        load_profile(root,env)
        return subprocess.run([base/"runtime/python.exe","-B","-X","utf8",base/"scripts/studio.py",*args],
                              env=env).returncode


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path)
    commands=parser.add_subparsers(dest="action",required=True)
    command=commands.add_parser("install")
    command.add_argument("zip",type=Path)
    command.add_argument("--sha256",required=True)
    command.add_argument("--root",type=Path,default=argparse.SUPPRESS)
    commands.add_parser("status")
    commands.add_parser("check").add_argument("folder",type=Path)
    commands.add_parser("rollback")
    commands.add_parser("run").add_argument("args",nargs=argparse.REMAINDER)
    a=parser.parse_args()
    if not a.root:
        require(os.getenv("LOCALAPPDATA"),"pass --root for this platform")
        a.root=Path(os.environ["LOCALAPPDATA"])/"Programs"/"MiaoAgent"
    root=a.root.resolve()
    if a.action=="run":
        return run(root,a.args)
    if a.action=="install":
        result=install(root,a.zip,a.sha256)
    elif a.action=="rollback":
        result=rollback(root)
    elif a.action=="check":
        result={"unverified_local_candidates":available(root,a.folder)}
    else:
        result=state(root)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 0


if __name__=="__main__":
    from zipfile import BadZipFile
    try:
        raise SystemExit(main())
    except (OSError,ValueError,KeyError,TypeError,BadZipFile,RuntimeError) as exc:
        # Avoid echoing arbitrary archive bytes or configuration text.
        print("Install operation failed:",str(exc) if type(exc) is ValueError else type(exc).__name__,file=sys.stderr)
        raise SystemExit(1)
