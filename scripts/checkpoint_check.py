"""Stop at a successful milestone, restart the daemon and resume a Qwen4 run exactly once."""
import argparse
import os
from pathlib import Path
import tempfile

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        os.environ.pop(key, None)

from coding_check import decide, project, require_edit
from isolated_check import stage_fixture
from parallel_check import test_approval


def check(base, args):
    repo, values, task = stage_fixture(base)
    before = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}

    def verify(work, expected):
        assert {p.name: p.read_bytes() for p in work.iterdir() if p.name != ".git"} == expected

    def deliver(api, pending, number):
        name, var, value = values[number]
        after = f"{var} = {value}\n"
        verify(work, expected)
        require_edit(pending, work, {name: after})
        test = decide(api, pending, True)
        test_approval(test)
        expected[name] = after.encode()
        verify(work, expected)
        result = decide(api, test, True)
        assert result["plan"][number]["job_id"] == test["pending"]["id"]
        verify(work, expected)
        return result

    expected = before.copy()
    with project(base) as api:
        run = api("sessions/phases/messages", {"mode": "isolated", "message_id": "stages", "text": task})
        path = "runs/" + run["id"]
        work = Path(run["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / run["id"])
        assert len(run["plan"]) == 3 and api(path + "/pause", {"after_step": True})["pause_after_step"]
        paused = deliver(api, run, 0)
        assert paused["state"] == "paused" and not paused["pause_after_step"]
        cp, = api("checkpoints")["items"]
        assert (cp["action"], cp["completed"], cp["step_id"], cp["files"]) == ("resume", 1, "2", 1)
        print("PASS Qwen4 stage one and scheduled pause before stage two", flush=True)

    with project(base) as api:
        assert api(path + "/checkpoints")["current"] == cp
        if args.app or args.tui:
            from checkpoint_clients_check import inspect_clients
            inspect_clients(api, paused, args.app, args.tui, args.shots)
        resume = {"checkpoint_seq": cp["seq"]}
        api(path + "/resume", {"checkpoint_seq": cp["seq"] - 1}, expect=409)
        item = work / "north.py"
        item.write_bytes(b"# external change\n")
        api(path + "/resume", resume, expect=409)
        assert api(path + "/checkpoints")["current"] == cp
        item.write_bytes(expected[item.name])
        print("PASS restart, unchanged cursor and rejection of stale or altered state", flush=True)
        next_run = api(path + "/resume", resume)
        api(path + "/resume", resume, expect=409)
        assert next_run["plan"][0] == paused["plan"][0] and next_run["plan"][1]["state"] == "active"
        done = deliver(api, next_run, 1)
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass"
        history = api(path + "/checkpoints")["history"]
        kinds = [event["kind"] for event in history]
        assert kinds[0] == "finished" and kinds.count("restored") == kinds.count("paused") == 1
        assert kinds.count("test") == kinds.count("edit") == 2
        events = api(path + "/events")
        assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
        assert [e["body"]["exit_code"] for e in events if e["kind"] == "test_result"] == [0, 0]
        assert not api("checkpoints")["items"]
        verify(repo, before)
        assert api(path + "/discard", {})["discarded"]
        print("PASS exactly two edits and test jobs, review passed, original unchanged", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    with tempfile.TemporaryDirectory(prefix="Miao resume ") as directory:
        check(Path(directory), parser.parse_args())
