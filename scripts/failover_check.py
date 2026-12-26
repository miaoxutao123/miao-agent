"""Verify opt-in budget routing in a standalone, one-microdollar cloud test project."""
import argparse
import json
from pathlib import Path
import secrets
import tempfile

from demo import fetch, port
from local import services
from providers import CLOUD


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("use a non-optimized interpreter")
    cfg = json.loads(CLOUD.read_text(encoding="utf-8"))
    cfg["project_budget_micros"]["cloud"] = 1
    gateway, daemon = port(), port()
    while daemon == gateway:
        daemon = port()
    cfg["listen"] = f"127.0.0.1:{gateway}"
    with tempfile.TemporaryDirectory(prefix="Miao failover ") as folder:
        base = Path(folder)
        work = base / "repo"
        work.mkdir()
        config = base / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        owner = secrets.token_urlsafe(32)
        with services(work, base, config, cfg, owner, daemon, cloud=True, context_tokens=32768):
            def api(route, body=None):
                return fetch(f"http://127.0.0.1:{daemon}/v1/" + route, owner, body, timeout=180)
            plan = api("parallel/route", {"title": "sample", "message_id": "plan",
                       "tasks": [{"id": "a", "text": "one"}, {"id": "b", "text": "two"}],
                       "routing": {"models": ["qwen4", "gpt-6.1-terra"], "complex": ["a"],
                                   "respect_balance": True}})["allocation"]
            assert plan["max_cost_micros"] == plan["available_micros"] == 1
            assert all(task["model"] == "qwen4" for task in plan["assignments"])
            marker = "BRANCH" + secrets.token_hex(3).upper()
            run = api("sessions/fallback/messages", {"message_id": "test", "role_or_model": "role:resilient",
                      "text": f"只原样回复 {marker}，不要使用工具。"})
            assert run["state"] == "completed" and marker in run["answer"]
            events = api("runs/" + run["id"] + "/events")
            trace, = [e["body"] for e in events if e["kind"] == "context_budget"]
            assert trace["model"] == "qwen4" and trace["fallback_from"] == "gpt-6.1-terra"
            assert trace["fallback_reason"] == "budget_exceeded"
            usage = api("usage")
            assert usage["spent_micros"] == usage["reserved_micros"] == 0
            assert [(r["model"], r["requests"]) for r in usage["models"] if r["requests"]] == [("qwen4", 1)]
            report = {"preflight": {k: trace[k] for k in ("model", "fallback_from", "fallback_reason")},
                      "usage": usage, "allocation": plan, "verified": True}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("PASS budget-aware preflight, one request to Qwen4, zero cloud generations")


if __name__ == "__main__":
    main()
