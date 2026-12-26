"""Release audit negatives use tiny in-memory fixtures, never downloaded packages."""
from hashlib import sha256
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/release_check.py"
spec = importlib.util.spec_from_file_location("release_check", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def archive(files):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return ZipFile(stream)


class ReleaseCheck(unittest.TestCase):
    def test_private_files_and_ambiguous_paths(self):
        for path in ("runtime/.env.local", ".runtime/state.db", "runtime/secrets.json", "runtime/id_rsa",
                     "../file", "dir/file:stream", "dir/./file", "bin/APP.exe"):
            with self.subTest(path=path), archive({"x/bin/app.exe": b"", "x/" + path: b""}) as z:
                with self.assertRaises(ValueError):
                    audit.members(z, "x/")

    def test_executable_paths_including_wide_strings(self):
        pe = b"MZ".ljust(60, b"\0") + (64).to_bytes(4, "little") + b"PE\0\0d\x86"
        audit.binary("bin/miao-tools.exe", pe, "2.3.4")
        for path in ("C:" + r"\Users\example\.cargo\src", "/home/example/go", "D:/src/dev/miao-agent/tools/"):
            for encoding in ("ascii", "utf-16le"):
                with self.assertRaisesRegex(ValueError, "personal build path"):
                    audit.binary("bin/miao-tools.exe", pe + path.encode(encoding), "2.3.4")

    def test_git_crlf_and_portable_source(self):
        name = "miao-agent/start.cmd"
        with archive({name: b"run\r\n"}) as src, archive({name: b"stale\n"}) as win:
            with patch.object(audit, "tag_files", return_value=[("start.cmd", b"run\n")]):
                with self.assertRaisesRegex(ValueError, "portable source mismatch"):
                    audit.packages(src, win, "2.3.4", "v2.3.4")
            with patch.object(audit, "tag_files", return_value=[("start.cmd", b"changed\n")]):
                with self.assertRaisesRegex(ValueError, "source differs from tag"):
                    audit.packages(src, win, "2.3.4", "v2.3.4")

    def test_evidence_covers_every_file_and_binds_packages(self):
        report = dict(portable="2.3.4", busy_rejected=True, bad_packages_rejected=True,
                      history_isolated=True, launcher=True)
        files = {"index.html": b"test", "v2-install-final.json": json.dumps(report).encode(),
                 "packages.txt": b"a" * 64 + b"  source.zip\r\n"}
        files["SHA256SUMS.txt"] = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items())

        def verify(expected):
            with archive({"verification-2.3.4/" + k: v for k, v in files.items()}) as z:
                audit.verification(z, "2.3.4", {"source.zip": expected})

        verify("a" * 64)
        with self.assertRaisesRegex(ValueError, "packages.txt"):
            verify("b" * 64)
        files["extra.html"] = b"new"
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            verify("a" * 64)
