"""Inspect two review rounds in the Windows app, using a temporary quota.py fixture."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from coding_check import project, require_edit
from reviewer_check import approve_checks, fixture

ROOT = Path(__file__).resolve().parents[1]


def inspect_app(api, rid, shots=None):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
    env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port), MIAO_REVIEWER_RUN=rid,
               MIAO_APP_EXE=str(ROOT / "bin/miao-app.exe"))
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
        env["MIAO_APP_SHOTS"] = str(shots.resolve())
    subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", "--reviewer"],
                   cwd=ROOT, env=env, check=True, timeout=150)


def check(base, shots):
    repo = base / "repo"
    task, first, fixed = fixture(repo)
    original = (repo / "quota.py").read_bytes()
    with project(base) as api:
        assert "qwen4" in api("models")
        first_edit = api("sessions/quota/messages", {
            "mode": "isolated", "message_id": "review-in-app", "text": task, "max_reworks": 1
        })
        work = Path(first_edit["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve()) and not work.is_relative_to(repo.resolve())
        require_edit(first_edit, work, {"quota.py": first})
        repair = approve_checks(api, first_edit)
        require_edit(repair, work, {"quota.py": fixed})
        assert (work / "quota.py").read_bytes() == first.encode()
        assert repair["review"]["verdict"] == "changes_requested"
        assert any(i["path"] == "quota.py" and i["line"] == 2 for i in repair["review"]["findings"])
        done = approve_checks(api, repair)
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass", done
        rid = done["id"]
        assert [r["round"] for r in done["reviews"]] == [1, 2]
        assert (work / "quota.py").read_bytes() == fixed.encode()
        print("PASS Qwen4 triggered repair and two review rounds", flush=True)
        inspect_app(api, rid, shots)
        assert not api("changes") and not api("runs/" + rid)["published"]
        assert (repo / "quota.py").read_bytes() == original
        assert not any(e["kind"] == "publication" for e in api("runs/" + rid + "/events"))
        print("PASS read-only desktop review left the original project unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao app reviewer ") as folder:
        check(Path(folder), args.shots)
