"""Exercise cancellation, local model accounting and offline recovery without user data."""
import json
from pathlib import Path
import secrets
import tempfile
import time

from demo import fetch, port
from local import services, single_owner, STRATA
from state import backup, restore


def check(root, priced):
    work, state = root / "work", root / "state"
    work.mkdir(parents=True)
    state.mkdir()
    cfg = json.loads(STRATA.read_text(encoding="utf-8"))
    if priced:
        # Synthetic price for testing the admission decision, never an actual tariff.
        cfg["models"]["qwen4"]["price"] = {"input_micros_per_million": 1, "output_micros_per_million": 1000000}
        cfg["project_budget_micros"] = {"strata": 2049}
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg["listen"] = f"127.0.0.1:{gw}"
    config = root / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf-8")
    token = secrets.token_hex(32)

    def api(path, data=None, expect=200):
        return fetch(f"http://127.0.0.1:{ag}/v1/" + path, token, data, expect, timeout=120)

    def send(mid):
        return api("sessions/check/messages", {"message_id": mid, "role_or_model": "model:qwen4",
                                               "text": "不用工具，只回复整数。13 加 29 等于多少？"})

    with single_owner(state), services(work, state, config, cfg, token, port=ag, strata=True):
        if priced:
            first = send("first")
            assert "42" in first["answer"]
            usage = api("usage")
            model, = usage["models"]
            assert model["input_tokens"] > 0 and model["output_tokens"] > 0
            assert usage["spent_micros"] == model["cost_micros"] == model["output_tokens"] + 1, usage
            assert usage["reserved_micros"] == 0
            second = send("second")
            assert second["state"] == "blocked" and second["failure"]["reason"] == "budget_exceeded", second
            assert api("usage") == usage
            print("PASS real tokens, synthetic tariff and rejection before second generation")
            pending = api("tests", {})
        else:
            run = api("sessions/check/messages?async=1", {
                "message_id": "long", "text": "不要用工具。请分行列出 1 到 500，每行解释一个数字。"}, 202)
            path = "runs/" + run["id"]
            deadline = time.monotonic() + 90
            while not any(e["kind"] == "text_delta" for e in api(path + "/events")):
                assert time.monotonic() < deadline and api(path)["state"] in ("ready", "inferring")
                time.sleep(.08)
            assert api(path + "/cancel", {})["state"] == "cancelled"
            while api("models")["qwen4"]["inflight"] != 0 or api("activity")["runs"]:
                assert time.monotonic() < deadline
                time.sleep(.1)
            assert not any(e["kind"] == "dispatched" for e in api(path + "/events"))
            assert api(path)["state"] == "cancelled"
            assert "42" in send("after-cancel")["answer"]
            print("PASS cancellation after first real tokens, freed slot and same-session follow-up")
            return
    snapshot, restored = root / "snapshot", root / "restored"
    backup(state, snapshot)
    restore(snapshot, restored)
    with single_owner(restored), services(work, restored, config, cfg, token, port=ag, strata=True):
        assert api("runs/" + first["id"])["answer"] == first["answer"]
        assert api("usage") == usage
        path = "runs/" + pending["id"]
        assert api(path)["state"] == "unknown"
        op = pending["pending"]
        api(path + "/approvals/" + op["id"], {"allow": True, "fingerprint": op["fingerprint"]}, expect=409)
        assert not api("jobs")
        print("PASS restored answer and gateway ledger, stale approval refused")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp) / "priced", True)
        check(Path(tmp) / "cancel", False)
