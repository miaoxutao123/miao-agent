"""Pre-authorize separated Qwen4 batches in one temporary project. No client writes between waves."""
import argparse
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

from coding_check import project
from local import single_owner
from parallel_check import fixture
from watch_check import validate


def timestamp(at):
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")


def save(path, data):
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


@contextmanager
def awake(enabled):
    """Request system availability only for this thread's lifetime. The display may sleep."""
    if not enabled:
        yield
        return
    import ctypes
    control = ctypes.windll.kernel32.SetThreadExecutionState
    if not control(0x80000001):
        raise OSError("could not request system availability")
    try:
        yield
    finally:
        control(0x80000000)


def prepare(api, body, digests, args, report):
    routes = []
    for i in range(args.batches):
        item = api("parallel", body | {"deferred": True, "message_id": f"wave-{i}",
                                     "title": f"夜间验收 {i+1} · 区域配额与合计"})
        assert not any(t["run_id"] for t in item["tasks"])
        routes.append("parallel/" + item["id"])
    first = int(time.time()) + args.delay_seconds
    grants = []
    for i, route in enumerate(routes):
        due = first + i * args.interval_seconds
        approval = api(route + "/watch", {"action": "start", "revision": 0, "minutes": 20,
                       "max_approvals": 6, "test_profile": "python_unittest", "idle_minutes": 8,
                       "start_at": due, "paths": list(digests), "outputs": digests})
        assert approval["state"] == "active" and approval["pinned"] and not approval["used"]
        report["waves"].append({"batch": i + 1, "scheduled": timestamp(due), "state": "scheduled"})
        grants.append((route, approval["id"], due))
    assert time.time() < first and not api("activity")["runs"]
    report["status"] = "watching"
    report["last_scheduled"] = timestamp(due)
    return grants


def verify(api, route, key, due, lease, repo, original, digests, unique):
    group = api(route)
    ids = [t["run_id"] for t in group["tasks"]]
    assert len(set(ids)) == 3 and all(ids)
    group = validate(api, route, lease, key, ids[:2], repo, original, digests)
    start = min(e["at"] for rid in ids for e in api(f"runs/{rid}/events"))
    assert start >= due
    ops = {h["operation_id"] for h in lease["history"]}
    assert ops.isdisjoint(unique) and len(ops) == 6
    unique.update(ops)
    receipts = lease["receipts"]
    assert [r["result"] for r in receipts if r["kind"] == "test_result"] == [0, 0, 0]
    return {"state": "verified", "first_event": timestamp(start), "started_late_s": start - due,
            "finished": timestamp(lease["ended_at"]), "approvals": len(ops), "tests": 3,
            "tokens": group["quality"]["total_tokens"], "published": False}


def verdict(report, restart_after):
    if report["max_gap_s"] > 90:
        return "gap"
    if restart_after is not None:
        # Check the actual order, even if the next batch ran before its first poll.
        restart = next((r for r in report["restarts"] if r["type"] == "planned"), None)
        if not restart or restart.get("after_batches") != restart_after:
            return "missed_restart"
        if restart["at"] >= report["waves"][restart_after]["first_event"]:
            return "missed_restart"
    return "passed"


def exercise(base, args, report):
    repo = base / "repo"
    body, expected = fixture(repo)
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    digests = {p: sha256(text.encode()).hexdigest() for p, text in expected.items()}
    unique, grants = set(), []
    planned_restart = args.restart_after
    last = None
    while True:
        with project(base, expose_process=True) as api:
            if not grants:
                grants = prepare(api, body, digests, args, report)
            else:
                for route, key, _ in grants:
                    assert api(route + "/watch")["id"] == key, "authorization changed after restart"
            try:
                while True:
                    if args.output.with_suffix(".stop").exists():
                        report["status"] = "stopped"
                        return
                    if api.daemon.poll() is not None or api.gateway.poll() is not None:
                        raise ConnectionError("test service exited")
                    api("activity")
                    now = time.time()
                    gap = now - last if last is not None else 0
                    last = now
                    report["max_gap_s"] = max(report["max_gap_s"], round(gap, 2))
                    report["heartbeats"] += 1
                    report["updated"] = timestamp(now)
                    wake = 30
                    for wave, (route, key, due) in zip(report["waves"], grants):
                        if wave["state"] == "verified":
                            continue
                        if now < due:
                            wake = min(wake, due - now)
                            continue
                        lease = api(route + "/watch")
                        wave.update(state=lease["state"], approvals=lease["used"])
                        if lease["state"] == "active":
                            if now > due + 1230:
                                raise TimeoutError("lease did not terminate")
                            wake = 2
                        elif lease["state"] == "finished":
                            wave.update(verify(api, route, key, due, lease, repo, original, digests, unique))
                            report["verified"] += 1
                            report["unique_approvals"] = len(unique)
                            print("PASS night batch", wave, flush=True)
                        else:
                            raise AssertionError("a lease needs attention")
                    save(args.output, report)
                    if report["verified"] == len(grants):
                        for route, _, _ in grants:
                            assert api(route + "/discard", {})["state"] == "discarded"
                        report["status"] = verdict(report, args.restart_after)
                        return
                    if (planned_restart == report["verified"] and time.time() < grants[planned_restart][2]
                            and not api("activity")["runs"]):
                        planned_restart = None
                        report["restarts"].append({"at": timestamp(time.time()), "type": "planned",
                                                   "after_batches": report["verified"]})
                        api.daemon.kill()
                        api.daemon.wait(15)
                        break
                    time.sleep(max(0.2, wake))
            except (OSError, RuntimeError):
                if api.daemon.poll() is None and api.gateway.poll() is None:
                    raise
                if sum(x["type"] == "unexpected" for x in report["restarts"]) >= 2:
                    raise
                report["restarts"].append({"at": timestamp(time.time()), "type": "unexpected"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batches", type=int, default=9)
    parser.add_argument("--interval-seconds", type=int, default=3600)
    parser.add_argument("--delay-seconds", type=int, default=20)
    parser.add_argument("--restart-after", type=int)
    parser.add_argument("--keep-awake", action="store_true", help="Windows only, release on process exit")
    args = parser.parse_args()
    if (not __debug__ or not 2 <= args.batches <= 24 or args.interval_seconds < 30 or args.delay_seconds < 5
            or args.delay_seconds + (args.batches - 1) * args.interval_seconds > 86400
            or args.restart_after is not None and not 0 <= args.restart_after < args.batches
            or args.output.suffix != ".json" or args.keep_awake and os.name != "nt"):
        parser.error("invalid schedule or target, use --help")
    for key in ("MIAO_OPENAI_KEY", "MIAO_KIMI_KEY", "OPENAI_API_KEY"):
        os.environ.pop(key, None)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists() or args.output.with_suffix(".stop").exists():
        parser.error("choose a fresh report name")
    start = time.time()
    report = dict(schema="miao.night.v1", model="qwen4", started=timestamp(start), status="starting",
                  interval_s=args.interval_seconds, heartbeats=0, max_gap_s=0, verified=0,
                  unique_approvals=0, waves=[], restarts=[], pid=os.getpid())
    save(args.output, report)
    try:
        with awake(args.keep_awake), tempfile.TemporaryDirectory(prefix="Miao night ") as folder:
            base = Path(folder)
            with single_owner(base):
                exercise(base, args, report)
    except BaseException as exc:
        report.update(status="failed", error=type(exc).__name__)
        raise
    finally:
        end = time.time()
        report.update(ended=timestamp(end), elapsed_s=round(end-start, 2),
                      crossed_midnight=timestamp(start)[:10] != timestamp(end)[:10])
        save(args.output, report)
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
