"""Offline Windows x64 ZIP for the standalone conversation library."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys
import zipfile

from portable import DIGEST, EMBED, ROOT, verify

SOURCES = ("app.py", "archive.py", "conversations.py", "README.md")
RUNTIME = """python.exe pythonw.exe python3.dll python314.dll python314.zip
vcruntime140.dll vcruntime140_1.dll sqlite3.dll _sqlite3.pyd unicodedata.pyd
_decimal.pyd _queue.pyd _uuid.pyd _bz2.pyd _lzma.pyd _zstd.pyd
_ctypes.pyd libffi-8.dll _socket.pyd select.pyd LICENSE.txt""".split()
TK_FILES = (
    "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "DLLs/zlib1.dll",
    "Lib/tkinter/__init__.py", "Lib/tkinter/constants.py", "Lib/tkinter/ttk.py",
    "Lib/tkinter/commondialog.py", "Lib/tkinter/filedialog.py", "Lib/tkinter/messagebox.py",
    "Lib/tkinter/dialog.py", "Lib/tkinter/simpledialog.py", "Lib/tkinter/font.py",
    "Lib/tkinter/scrolledtext.py", "Lib/tkinter/colorchooser.py",
    "tcl/tcl8.6/tclIndex", "tcl/tcl8.6/*.tcl", "tcl/tcl8.6/encoding/*.enc",
    "tcl/tcl8.6/msgs/*.msg", "tcl/tcl8/*/*.tm", "tcl/tcl8/*/platform/*.tm",
    "tcl/tk8.6/license.terms", "tcl/tk8.6/tclIndex", "tcl/tk8.6/*.tcl",
    "tcl/tk8.6/ttk/*.tcl", "tcl/tk8.6/msgs/*.msg",
)
TK_DIGEST = "98d71f92905a2c2ae25b6fd30f15dd57c0a85fb17b5f846ba65a4a9cdfb70972"
LAUNCH = r"""@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "TCLLIBPATH="
set "TCL_LIBRARY=%~dp0runtime\tcl\tcl8.6"
set "TK_LIBRARY=%~dp0runtime\tcl\tk8.6"
if /i "%~1"=="--check" goto check
if /i "%~1"=="--self-test" goto test
start "" "%~dp0runtime\pythonw.exe" -I -B -X utf8 "%~dp0library\app.py"
exit /b %errorlevel%
:check
"%~dp0runtime\python.exe" -I -B -X utf8 "%~dp0check.py"
exit /b %errorlevel%
:test
"%~dp0runtime\python.exe" -I -B -X utf8 "%~dp0library\app.py" --self-test
exit /b %errorlevel%
"""
CHECK = '''import sqlite3, sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

root = Path(__file__).resolve().parent
assert root == Path.cwd() and sys.flags.isolated
assert all(Path(p).resolve().is_relative_to(root) for p in sys.path)
for name in ("app.py", "archive.py", "conversations.py"):
    compile((root / "library" / name).read_bytes(), name, "exec")
db = sqlite3.connect(":memory:")
assert db.execute("SELECT 42").fetchone() == (42,)
db.close()
window = tk.Tk()
window.withdraw()
try:
    for key in ("tcl_library", "tk_library"):
        assert Path(str(window.tk.getvar(key))).resolve().is_relative_to(root / "runtime")
    tree = ttk.Treeview(window)
    tree.insert("", "end", text="ok")
    window.update_idletasks()
    print("PASS", sys.version.split()[0], "Tcl/Tk", window.tk.call("info", "patchlevel"),
          "SQLite", sqlite3.sqlite_version)
finally:
    window.destroy()
'''


def read_file(base, path):
    if path.resolve(strict=True) != path or not path.is_relative_to(base) or not path.is_file():
        raise ValueError("expected regular file: " + path.name)
    return path.read_bytes()


def tk_payload():
    base = Path(sys.base_prefix).resolve()
    files = {}
    for pattern in TK_FILES:
        for path in base.glob(pattern):
            name = path.relative_to(base).as_posix().removeprefix("DLLs/")
            files[name] = read_file(base, path)
    manifest = "".join(sha256(data).hexdigest() + "  " + name + "\n" for name, data in sorted(files.items()))
    if sha256(manifest.encode()).hexdigest() != TK_DIGEST:
        raise ValueError("expected pinned CPython 3.14.6 x64 Tcl/Tk 8.6.15 files")
    return files


def build(cache, output, source=ROOT / "library"):
    if sys.platform != "win32" or sys.version_info[:3] != (3, 14, 6) or sys.maxsize != 2**63 - 1:
        raise ValueError("use Windows x64 CPython 3.14.6")
    embed = cache / EMBED
    verify(embed, DIGEST)
    with zipfile.ZipFile(embed) as archive:
        files = {"runtime/" + name: archive.read(name) for name in RUNTIME}
    files.update({"runtime/" + name: data for name, data in tk_payload().items()})
    files["runtime/python314._pth"] = b"python314.zip\n.\nLib\n../library\n"
    files["MiaoLibrary.cmd"] = LAUNCH.replace("\n", "\r\n").encode("ascii")
    files["check.py"] = CHECK.encode("ascii")
    for name in SOURCES:
        data = read_file(source, source / name)
        if name.endswith(".py"):
            compile(data, name, "exec")
        if str(ROOT) in data.decode("utf-8") or str(Path.home()) in data.decode("utf-8"):
            raise ValueError("source contains a machine-local path: " + name)
        files["library/" + name] = data
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x") as archive:
        for name, data in sorted(files.items()):
            item = zipfile.ZipInfo("MiaoLibrary/" + name)
            archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != len(files):
            raise ValueError("archive verification failed")
    print(sha256(output.read_bytes()).hexdigest(), output.name, output.stat().st_size, "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.runtime_cache, args.output)
