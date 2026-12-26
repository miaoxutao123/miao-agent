"""Offline connection setup and real Go + AgentFlow routing on throwaway state."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import tempfile
from threading import Thread
from unittest.mock import patch

from demo import fetch, launch, port
import gateway_setup
import local


@contextmanager
def provider(model, key, *, responses=False):
    """Serve only the exact model, path and credential expected by this fixture."""
    seen = []
    endpoint = "/fixture/v1" if responses else "/v1"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, payload, mime="application/json"):
            data = payload.encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            expected = ["Bearer " + key] if key else []
            if self.headers.get_all("Authorization", []) != expected:
                self.reply(401, "{}")
                return False
            return True

        def do_GET(self):
            seen.append(("models", False))
            if not self.authorized():
                return
            if self.path != endpoint + "/models":
                return self.reply(404, "{}")
            self.reply(200, json.dumps({"data": [{"id": model}]}))

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("generate", bool(body.get("tools"))))
            if not self.authorized():
                return
            suffix = "/responses" if responses else "/chat/completions"
            if (self.path != endpoint + suffix or body.get("model") != model or
                    body.get("stream") is not True or (key and key in json.dumps(body))):
                return self.reply(400, "{}")
            text = "fixture-" + model
            if responses:
                message = dict(type="message", status="completed", content=[dict(type="output_text", text=text)])
                final = dict(type="response.completed", response=dict(status="completed", output=[message]))
                events = [json.dumps(final)]
            else:
                if "tools" in body:
                    return self.reply(422, "{}")
                events = [json.dumps(dict(choices=[dict(index=0, delta=dict(content=text),
                                                        finish_reason="stop")])), "[DONE]"]
            self.reply(200, "".join(f"data: {event}\n\n" for event in events), "text/event-stream")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}" + endpoint, seen
        finally:
            server.shutdown()
            thread.join()


def check(root):
    file = root / "configuration" / "profiles.dat"
    work, state = root / "work", root / "state"
    work.mkdir()
    state.mkdir()
    key, owner = secrets.token_hex(24), secrets.token_urlsafe(32)

    def clean(value):
        assert key not in json.dumps(value), "provider credential in a public response"
        return value

    def setup(action, ok=True, **fields):
        result = clean(gateway_setup.exchange(file, {"action": action, **fields}))
        assert result["ok"] is ok, f"unexpected setup status for {action}"
        assert all("api_key" not in item for item in result["profiles"])
        return result

    def isolated_launch(args, env, address):
        # Keep all process launches real, while isolating the launcher's shared variable DB.
        if "MIAO_VARIABLE_DB" in env:
            env = dict(env, MIAO_VARIABLE_DB=str(state / "variables.sqlite3"))
        assert all(key not in str(value) for value in (*args, *env.values()))
        return launch(args, env, address)

    def exercise(active, other):
        assert gateway_setup.selected(file) == active
        cfg = gateway_setup.config(active)
        gw, agent = port(), port()
        while gw == agent:
            agent = port()
        cfg["listen"] = f"127.0.0.1:{gw}"
        path = state / "launch.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        assert key not in path.read_text(encoding="utf-8") and not cfg["models"]
        api = f"http://127.0.0.1:{agent}/v1"

        def request(route, body=None):
            try:
                return clean(fetch(api + route, owner, body))
            except RuntimeError:
                raise AssertionError("unexpected AgentFlow HTTP status") from None

        with patch.object(local, "launch", isolated_launch), local.services(
                work, state, path, cfg, owner, port=agent, profiles=file):
            catalog = request("/models")
            assert set(catalog) == {"simple", "alternate"}
            assert catalog["simple"]["tools"] is False and catalog["alternate"]["tools"] is True
            for alias, explicit in ((active, False), (other, True)):
                msg = {"message_id": secrets.token_hex(8), "text": "Reply briefly without tools."}
                if explicit:
                    msg["role_or_model"] = "model:" + alias
                view = request("/sessions/profiles/messages", msg)
                assert view["state"] == "completed", (alias, explicit, view["state"])
                expected = "fixture-chat" if alias == "simple" else "fixture-responses"
                assert view["answer"] == expected, "incorrect route or completion"
                events = request("/runs/" + view["id"] + "/events")
                assert [e["body"]["model"] for e in events if e["kind"] == "model"] == [alias]
                assert not any(e["kind"] == "dispatched" for e in events)
        assert key not in path.read_text(encoding="utf-8")

    with provider("chat", key) as (first, a), provider("responses", "", responses=True) as (second, b):
        plain = dict(alias="simple", base_url=first, protocol="openai_chat", tools=False)
        alternate = dict(alias="alternate", base_url=second + "/responses", model="responses",
                         protocol="openai_responses", tools=True)
        assert setup("models", profile=dict(plain, api_key=key))["models"] == ["chat"]
        plain["model"] = "chat"
        saved = setup("save", profile=dict(plain, api_key=key), activate=True)
        assert saved["active"] == "simple" and saved["profiles"][0]["has_key"]
        setup("test", alias="simple")
        assert setup("models", profile=plain)["models"] == ["chat"]
        setup("save", profile=alternate)
        setup("test", alias="alternate")
        assert setup("models", alias="alternate")["models"] == ["responses"]
        before = (len(a), len(b))
        for action in ("save", "models", "test"):
            setup(action, ok=False, profile=dict(plain, base_url=second))
        assert before == (len(a), len(b)), "changed destination contacted using a saved key"
        assert setup("list")["active"] == "simple"
        exercise("simple", "alternate")
        setup("activate", alias="alternate")
        exercise("alternate", "simple")
        assert a.count(("generate", False)) == 3 and not any(tools for _, tools in a)
        assert sum(action == "generate" for action, _ in b) == 3
        assert setup("disable")["active"] == ""
        assert len(setup("list")["profiles"]) == 2
        return dict(profiles=2, probes=2, sessions=1, completed=4, restarts=1, cross_address_rejections=3)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable acceptance assertions.")
    with tempfile.TemporaryDirectory(prefix="miao-gateway-check-") as folder:
        print(json.dumps(check(Path(folder))))
