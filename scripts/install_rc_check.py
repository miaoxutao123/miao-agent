"""Synthetic install/update/recovery checks. Never selects a real application profile."""
from argparse import ArgumentParser
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zipfile

import install_rc as app


def hash_file(path):
    with path.open("rb") as f:
        from hashlib import file_digest
        return file_digest(f,"sha256").hexdigest()


def fixture(directory,version,extra=None,omit=None):
    path=directory/f"miao-agent-{version}-windows-x64.zip"
    with zipfile.ZipFile(path,"w") as z:
        for name in sorted(app.REQUIRED):
            if name==omit:
                continue
            body=json.dumps({"version":version}) if name.startswith("desktop/") else "inert-test-stub"
            z.writestr("miao-agent/"+name,body)
        if extra:
            z.writestr(extra,"bad member")
    if extra and "\\" in extra:
        # Windows ZipFile.writestr canonicalizes separators. Preserve the malicious
        # member verbatim in both local and central headers for this test.
        path.write_bytes(path.read_bytes().replace(extra.replace("\\","/").encode(),extra.encode()))
    return path,hash_file(path)


def rejected(fn,*args):
    try:
        fn(*args)
    except (ValueError,zipfile.BadZipFile):
        return True
    raise AssertionError("expected rejection")


def run(package=None,digest=None):
    report={}
    with TemporaryDirectory(prefix="Miao-setup-check-") as tmp:
        base=Path(tmp)
        root=base/"managed space"
        one="1.0.0-rc.1"
        two="1.0.0-rc.2"
        first=fixture(base,one)
        second=fixture(base,two)
        rejected(app.install,root,first[0],"0"*64)
        assert not root.exists()
        assert app.install(root,*first)["active"]==one
        sample=root/"workspace"/"说明.txt"
        assert not sample.exists()
        sample.write_text("keep me",encoding="utf8")
        assert app.install(root,*first)["previous"] is None
        assert app.available(root,base)==[{"version":two,"file":second[0].name}]
        assert app.state(root)["active"]==one
        old=root/"releases"/one
        (root/"config"/"custom.json").write_text("{}",encoding="utf8")
        (root/"workspace"/"sample.txt").write_text("demo",encoding="utf8")
        relative=Path(".runtime")/"sample"/"flow.db"
        path=old/relative
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as db:
            db.execute("create table fixture(mark text)")
            db.execute("insert into fixture values ('version one')")
        db.close()
        original=hash_file(path)
        marker=root/".running-77.lock"
        with app.lock(marker):
            rejected(app.install,root,*second)
        with app.lock(path.parent/"instance.lock"):
            rejected(app.install,root,*second)
        assert app.state(root)["active"]==one and not (root/"releases"/two).exists()
        report["busy_rejected"]=True
        for name in ["miao-agent/../outside","miao-agent/.env","miao-agent/.runtime/test",
                     "miao-agent/dir\\bad","miao-agent/bin/miao-APP.EXE"]:
            rejected(app.install,root,*fixture(base,"2.0.0",name))
        rejected(app.install,root,*fixture(base,"2.0.1",omit="runtime/python.exe"))
        corrupt=base/"bad.zip"
        corrupt.write_bytes(b"not an archive")
        rejected(app.install,root,corrupt,hash_file(corrupt))
        assert app.state(root)["active"]==one and not list(root.glob(".stage-*"))
        report["bad_packages_rejected"]=True
        assert app.install(root,*second)["active"]==two
        assert sample.read_text(encoding="utf8")=="keep me"
        new=root/"releases"/two
        assert hash_file(new/relative)==original and (root/"config"/"custom.json").is_file()
        with sqlite3.connect(new/relative) as db:
            db.execute("alter table fixture add column new_field int")
        db.close()
        after=hash_file(new/relative)
        assert after!=original
        with app.lock(new/relative.parent/"instance.lock"):
            rejected(app.rollback,root)
        assert app.rollback(root)["active"]==one
        assert hash_file(path)==original and hash_file(new/relative)==after
        assert (root/"workspace"/"sample.txt").read_text(encoding="utf8")=="demo"
        assert app.rollback(root)["active"]==two and hash_file(new/relative)==after
        report["history_isolated"]=True
        assert app.managed_root(new)==root and app.managed_root(root) is None
        rejected(app.managed_root,old)
        (root/"config"/".env").write_text("MIAO_STRATA_KEY='fixture'\nUNTRUSTED_SETTING=ignored",encoding="utf8")
        env={"MIAO_STRATA_KEY":"override"}
        app.load_profile(root,env)
        assert env=={"MIAO_STRATA_KEY":"override"}
        def fake_run(command,env):
            assert command[0]==new/"runtime/python.exe"
            assert (str(root/"workspace") in command)==("--offline" not in command)
            assert env=={"MIAO_STRATA_KEY":"fixture"}
            rejected(app.rollback,root)
            return type("Completed",(),dict(returncode=0))
        with patch.object(app.subprocess,"run",side_effect=fake_run), patch.dict(app.os.environ,{},clear=True):
            assert app.run(root,["--","--both"])==0
            assert app.run(root,["--","--offline"])==0
        report["launcher"]=True
        if package:
            trial=base/"portable test"
            mounted=app.install(trial,package,digest)
            installed=app.release(trial,mounted["active"])
            assert (installed/"bin"/"miao-app.exe").stat().st_size>1000
            assert not (installed/".env").exists()
            report["portable"]=mounted["active"]
    return report


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--zip",type=Path)
    p.add_argument("--sha256")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    if not __debug__ or bool(a.zip)!=bool(a.sha256) or a.output and a.output.exists():
        p.error("enable assertions, provide both distribution arguments or neither, use fresh output")
    result=run(a.zip,a.sha256)
    if a.output:
        with a.output.open("x",encoding="utf8") as stream:
            json.dump(result,stream,indent=2)
    print("PASS",result)
