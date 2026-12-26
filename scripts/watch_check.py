"""Leave a group without a connected client. Pin every output to one synthetic file image."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        os.environ.pop(key, None)

from coding_check import project
from parallel_check import fixture, wait


def run(base, args, number):
    repo = base / "repo"
    body, expected = fixture(repo)
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    outputs = {path: sha256(text.encode()).hexdigest() for path, text in expected.items()}
    leases = {}
    with project(base) as api:
        groups = [api("parallel", body | {"message_id": f"parallel-{i}"}) for i in range(args.groups)]
        for group in groups:
            ready = wait(api, group, lambda g: all(t["pending"] == "edit_files" for t in g["tasks"][:2]))
            leases["parallel/" + group["id"]] = [t["run_id"] for t in ready["tasks"][:2]]
        grants = {}
        for route in leases:
            lease = {"action": "start", "minutes": 60, "max_approvals": 6, "revision": 0,
                     "test_profile": "python_unittest", "paths": list(expected), "outputs": outputs, "delay_seconds": 6}
            grant = api(route + "/watch", lease)
            assert grant["state"] == "active" and grant["pinned"] and not grant["used"]
            grants[route] = grant["id"]
        assert set(api("activity")["watches"]) == {g["id"] for g in groups}

    # No API writes between restart and completion of the last group.
    start = time.monotonic()
    with project(base) as api:
        end = start + 300 * args.groups
        while time.monotonic() < end:
            time.sleep(3)
            states = {route: api(route + "/watch") for route in leases}
            if any(w["state"] not in ("active", "finished") for w in states.values()):
                break
            if all(w["state"] == "finished" for w in states.values()):
                break
        elapsed = round(time.monotonic() - start, 2)
        completed = [validate(api, route, states[route], grants[route], before, repo, original, outputs)
                     for route, before in leases.items()]
        votes = [e for w in states.values() for e in w["history"]]
        assert len(set(e["operation_id"] for e in votes)) == args.groups * 6
        if (args.app or args.tui) and number == 1:
            from watch_clients_check import inspect_clients
            inspect_clients(api, completed[0], args.app, args.tui, args.shots)
        for route in leases:
            assert api(route + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        return {"round": number, "groups": args.groups, "members": 3 * args.groups, "approvals": len(votes),
                "edits": 3 * args.groups, "suite_passes": 3 * args.groups, "restored": True, "published": False,
                "unattended_s": elapsed, "tokens": sum(g["quality"]["total_tokens"] for g in completed)}


def validate(api, route, watch, grant, before, repo, original, outputs):
    assert watch["id"] == grant and watch["state"] == "finished", (watch["state"], watch["reason"], watch["used"])
    assert watch["used"] == 6 and len({e["operation_id"] for e in watch["history"]}) == 6
    done = api(route)
    assert done["state"] == "ready_to_merge" and not done["integration"]
    assert done["watch"] == watch and [t["run_id"] for t in done["tasks"][:2]] == before
    changes = {}
    for t in done["tasks"]:
        assert t["verdict"] == "pass"
        ev = api("runs/" + t["run_id"] + "/events")
        assert {e["body"]["model"] for e in ev if e["kind"] == "model"} == {"qwen4"}
        votes = [e["body"] for e in ev if e["kind"] == "approval"]
        assert len(votes) == 2 and all(v["actor"] == "watch" and v["allowed"] for v in votes)
        receipt, = [e["body"] for e in ev if e["kind"] == "test_result"]
        assert receipt["scope"] == "full" and receipt["exit_code"] == 0
        changes.update({f["path"]: f["sha256"] for e in ev if e["kind"] == "isolated_change" for f in e["body"]["files"]})
    assert changes == outputs
    assert original == {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--groups", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.rounds <= 100:
        parser.error("use a normal interpreter and 1..100 rounds")
    start = time.monotonic()
    report = {"mode": "strata", "model": "qwen4", "planned": args.rounds, "rounds": []}
    for i in range(1, args.rounds + 1):
        row = {"round": i, "error": "interrupted"}
        try:
            with tempfile.TemporaryDirectory(prefix="Miao watch ") as folder:
                row = run(Path(folder), args, i)
        except Exception as exc:
            row = {"round": i, "error": type(exc).__name__}
            raise
        finally:
            report["elapsed_s"] = round(time.monotonic() - start, 2)
            report["rounds"].append(row)
            if args.output:
                args.output.parent.mkdir(exist_ok=True, parents=True)
                args.output.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
        print("PASS restored watch", row, report["elapsed_s"], "s", flush=True)


if __name__ == "__main__":
    main()
