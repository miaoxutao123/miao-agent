"""Local, opt-in Blood compiler adapter for trusted pure test fixtures only."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
from textwrap import indent

ROOT = Path(__file__).resolve().parents[1]
BLOOD = ROOT / ".runtime/blood20/bin/blood.exe"
PIN = "f009f586d0c457d8cb13039a31ac25a3c4f589fbf1a258297eeae4cd4766e3a9"
VERSION = "0.0.23"

SAMPLE = """pub fn overtime(hours: i64) -> i64 {
    if hours <= 8 { 0 } else { (hours - 8) * 3 }
}"""
ASSERTIONS = """assert overtime(-1) == 0
assert overtime(8) == 0
assert overtime(9) == 3
assert overtime(15) == 21"""


def diagnostics(report):
    notes = list(report.get("diagnostics", []))
    if report.get("error"):
        notes.append(report["error"])
    for item in report.get("choices", []):
        probe = item.get("observation") or {}
        if detail := item.get("refusal") or probe.get("detail"):
            notes.append(f"{item['name']}: {detail}")
    return "\n".join(notes)


def verify(code: str, tests: str, folder: Path, *, clang: Path | None = None) -> dict:
    """Wrap trusted functions and an assertion body in one fresh package; never a security sandbox."""
    if not tests.strip():
        raise ValueError("tests must contain a Blood assertion body")
    result = dict(version=VERSION, engine="vm", phase="toolchain", exit_code=2, diagnostic="",
                  code_sha256=sha256(code.encode()).hexdigest(), tests_sha256=sha256(tests.encode()).hexdigest())
    if not BLOOD.is_file() or sha256(BLOOD.read_bytes()).hexdigest() != PIN:
        return result | {"diagnostic": "Expected pinned Windows x64 Blood 0.0.23 under .runtime/blood20"}
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="blood20-") as tmp:
        base = Path(tmp).resolve()
        work = base / "sample"
        work.mkdir()
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}}
        env.update({k: str(base) for k in ("TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")})
        env.update(BLOOD_NO_VERDICT_CACHE="1", PATH=str(Path(os.environ["SYSTEMROOT"]) / "System32"))
        files = {
            "package.blood": 'Package {\n    name: "sample"\n    version: "0.1.0"\n}\n',
            "lib.blood": "namespace sample\n\n" + code.strip() + "\n",
            "tests.blood": 'namespace sample\n\ntest "values" {\n' + indent(tests.strip(), "    ") + "\n}\n",
        }
        stages = [("check",), ("test", "--engine", "vm")]
        if clang is not None:
            env["BLOOD_CC"] = str(clang.resolve())
            files["main.blood"] = "namespace sample\n\npub fn main() {\n" + indent(tests.strip(), "    ") + "\n}\n"
            stages.append(("build", "sample.main", "--emit", "ir", "-o", "ir"))
        for name, source in files.items():
            (work / name).write_text(source, encoding="utf8", newline="\n")

        for args in stages:
            stage = args[0]
            result["phase"] = stage
            try:
                run = subprocess.run([BLOOD, *args, "--json"], cwd=work, env=env,
                                     capture_output=True, timeout=90)
            except subprocess.TimeoutExpired:
                return result | {"exit_code": 124, "diagnostic": "Blood timed out"}
            try:
                report = json.loads(run.stdout)
            except ValueError:
                return result | {"exit_code": run.returncode or 2,
                                 "diagnostic": (run.stderr or run.stdout).decode("utf8", "replace")[:1500]}
            if run.returncode or not report.get("ok"):
                reason = diagnostics(report) or run.stderr.decode("utf8", "replace") or "Blood stage failed"
                return result | {"exit_code": run.returncode or 1,
                                 "diagnostic": reason.replace(str(base), "<temporary>")[:1800]}
            if stage == "check":
                result["checked"] = True
            elif stage == "test":
                matches = [c for c in report["choices"] if c["name"] == "sample.values"]
                if (len(matches) != 1 or matches[0]["cached"] or matches[0]["engine"] != "vm"
                        or matches[0]["observation"]["stop"] != "Complete"
                        or matches[0]["observation"]["ran"] != 1):
                    return result | {"diagnostic": "Expected the fixed test to run once in the VM"}
                result.update(passed=report["passed"], executed=report["executed"], cached=report["cached"])
            else:
                shards = list((work / "ir").glob("*.ll"))
                if not shards or len(shards) != report["shards"] or not all(p.stat().st_size for p in shards):
                    return result | {"diagnostic": "Incomplete LLVM IR output"}
                result["ir_shards"] = len(shards)
    return result | {"phase": "complete", "exit_code": 0}


def smoke(folder, clang=None):
    trials = {}
    for name, source in (("type_error", SAMPLE.replace("{ 0 }", "{ false }")),
                         ("wrong_result", SAMPLE.replace("* 3", "* 2")), ("repaired", SAMPLE)):
        row = verify(source, ASSERTIONS, folder, clang=clang if name == "repaired" else None)
        trials[name] = row
        if row["phase"] == "toolchain":
            break
    ok = (trials["type_error"]["phase"] == "check" and "type_mismatch" in trials["type_error"]["diagnostic"]
          and trials["wrong_result"]["phase"] == "test" and "assertion_failed" in trials["wrong_result"]["diagnostic"]
          and trials["repaired"]["exit_code"] == 0)
    return {"schema": "miao.blood20", "ok": ok, "trials": trials}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--clang", type=Path, help="Optional trusted local clang.exe to also compile LLVM IR")
    cli.add_argument("--output", type=Path)
    opts = cli.parse_args()
    result = smoke(ROOT / ".runtime", opts.clang)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if opts.output:
        opts.output.write_text(text, encoding="utf8")
    print(text)
    raise SystemExit(0 if result["ok"] else 1)
