"""Prepare a synthetic reviewed branch with local Strata. Reject publication in the Windows app."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from coding_check import decide, kind, project, require_edit
from isolated_check import TASK, fixture

ROOT = Path(__file__).resolve().parents[1]


def check(base, shots):
    repo = base / "repo"
    git, before, after = fixture(repo)
    index, dirty = git("diff", "--cached"), git("diff")
    with project(base) as api:
        assert "qwen4" in api("models")
        assert any(p["available"] and p["name"] == "pytest" for p in api("test-profiles"))
        edit = api("sessions/desk/messages", {
            "mode": "isolated", "test_profile": "pytest", "text": TASK, "message_id": "desktop-review"
        })
        work = Path(edit["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve()) and not work.is_relative_to(repo.resolve())
        assert (work / "billing.py").read_bytes() == before.encode()
        require_edit(edit, work, {"billing.py": after})
        test = decide(api, edit, True)
        assert kind(test, "bg_start") == {"profile": "pytest"}
        assert (work / "billing.py").read_bytes() == after.encode()
        assert (repo / "billing.py").read_bytes() == before.encode()
        done = decide(api, test, True)
        rid = done["id"]
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass", done
        result = api("jobs/" + test["pending"]["id"])
        assert result["exit_code"] == 0 and "1 passed" in result["stdout_tail"], result
        preview = api("runs/" + rid + "/isolation")
        assert [f["path"] for f in preview["files"] if f["eligible"]] == ["billing.py"]
        assert not api("changes")
        print("PASS isolated Qwen4 edit, pytest and review", flush=True)

        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
        env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port), MIAO_ISOLATED_RUN=rid,
                   MIAO_APP_EXE=str(ROOT / "bin/miao-app.exe"))
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            env["MIAO_APP_SHOTS"] = str(shots.resolve())
        subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", "--isolated"],
                       cwd=ROOT, env=env, check=True, timeout=120)

        events = api("runs/" + rid + "/events")
        publication, = [e["body"] for e in events if e["kind"] == "publication"]
        trail = api("runs/" + publication + "/events")
        approval, = [e["body"] for e in trail if e["kind"] == "approval"]
        assert not approval["allowed"] and not approval["expired"]
        assert not any(e["kind"] == "dispatched" for e in trail)
        assert not api("runs/" + rid)["published"] and not api("changes")
        assert git("diff", "--cached") == index and git("diff") == dirty
        assert (repo / "billing.py").read_bytes() == before.encode()
        assert (work / "billing.py").read_bytes() == after.encode()
        assert not (repo / "generated.log").exists()
        print("PASS desktop rejection, no dispatch, original workspace and staged files intact")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao desktop isolated ") as folder:
        check(Path(folder), args.shots)
