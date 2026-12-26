"""Verify a scheduled group after a real daemon crash. Uses only a temporary synthetic project."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import time

from coding_check import project
from local import single_owner, supervise
from parallel_check import fixture
from watch_check import validate


def exercise(base, delay):
    repo = base / "repo"
    body, expected = fixture(repo)
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    digests = {path: sha256(value.encode()).hexdigest() for path, value in expected.items()}
    saved = {}
    result = {}
    started = time.monotonic()

    @contextmanager
    def start():
        with project(base, expose_process=True) as api:
            if not saved:
                group = api("parallel", body | {"deferred": True})
                assert all(not t["run_id"] for t in group["tasks"])
                route = "parallel/" + group["id"]
                planned = int(time.time()) + delay
                watch = api(route + "/watch", {"action": "start", "start_at": planned, "minutes": 60,
                            "max_approvals": 6, "revision": 0, "test_profile": "python_unittest",
                            "idle_minutes": 5, "paths": list(expected), "outputs": digests})
                assert watch["next_start_at"] == planned and not api("activity")["runs"]
                saved.update(route=route, planned=planned, key=watch["id"])
                # Terminate only the daemon created by this isolated acceptance script.
                api.daemon.kill()
                api.daemon.wait(10)
                print("PASS stopped scheduled daemon before the first generation", flush=True)
            else:
                route = saved["route"]
                before = api(route)
                assert before["watch"]["id"] == saved["key"]
                deadline = saved["planned"] + 360
                while time.time() < deadline:
                    state = api(route + "/watch")
                    if state["state"] != "active":
                        break
                    time.sleep(min(30, max(1, saved["planned"] - time.time())))
                ids = [t["run_id"] for t in api(route)["tasks"][:2]]
                final = validate(api, route, state, saved["key"], ids, repo, original, digests)
                first = min(e["at"] for t in final["tasks"] for e in api("runs/" + t["run_id"] + "/events"))
                assert first >= saved["planned"]
                result.update(model="qwen4", delay_seconds=delay, started_late_s=first-saved["planned"],
                              elapsed_s=round(time.monotonic()-started, 2), restarts=1, approvals=state["used"],
                              tests=3, published=False, tokens=final["quality"]["total_tokens"])
                assert api(route + "/discard", {})["state"] == "discarded"
                api("shutdown", {})
                assert api.daemon.wait(15) == 0
            yield api.gateway, api.daemon

    with single_owner(base):
        supervise(start, 1)
    assert result
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delay-seconds", type=int, default=15)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__ or not 5 <= args.delay_seconds <= 86400:
        parser.error("expected a normal interpreter and a delay from 5 to 86400 seconds")
    with tempfile.TemporaryDirectory(prefix="Miao schedule ") as directory:
        report = exercise(Path(directory), args.delay_seconds)
    print("PASS scheduled start", report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
