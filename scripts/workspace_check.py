"""Exercise two concurrent offline workspace owners. Stand in for only the desktop window."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from demo import ROOT, fetch
from local import WorkspaceLocked
import studio


def exercise(base):
    a, b = (base / name for name in ("项目 A & 1", "项目 B"))
    for folder in (a, b):
        folder.mkdir()
        (folder / "说明.txt").write_text("离线工作区", encoding="utf8")
    state = {folder: base / studio.workspace_state(folder, "demo").name for folder in (a, b)}
    assert state[a] != state[b] and studio.workspace_state(a, "demo").name == state[a].name
    for invalid in (ROOT, ROOT.parent, ROOT / ".runtime", ROOT / "bin", Path.home()):
        try:
            studio.workspace_state(invalid, "demo", desktop=True)
        except ValueError:
            continue
        raise AssertionError("unexpected project root")
    captured = {}

    def start(folder):
        args = ["studio.py", "--from-desktop", "--offline", "--workspace", str(folder), "--state", str(state[folder])]
        result = StringIO()
        with patch.object(sys, "argv", args), redirect_stdout(result):
            assert studio.main() == 0
        assert result.getvalue().strip() == "MIAO_READY"

    def window(command, cwd, env):
        assert cwd == ROOT and command[0].stem == "miao-app"
        owner = env["MIAO_DAEMON_TOKEN"]
        url = "http://127.0.0.1:" + env["MIAO_PORT"] + "/v1/"
        folder = Path(fetch(url + "workspace", owner)["workspace"])
        if folder == a:
            view = fetch(url + "sessions/demo/messages", owner, {"text": "demo", "message_id": "a"})
            assert view["state"] == "waiting"
            assert fetch(url + "workspace", owner)["run_counts"] == {"waiting": 1}
            prefs = dict(test_profile="pytest", max_reworks=2, isolated=True)
            hub = fetch(url + "workspace/hub", owner, {"action": "preferences", "preferences": prefs})
            assert hub["inbox"][0]["id"] == view["id"] and hub["preferences"] == prefs
            fetch(url + "workspace/hub", owner, {"action": "preferences",
                                               "preferences": prefs | {"approval_mode": "smart"}}, expect=400)
            captured.update(owner=owner, url=url)
            try:
                start(a)
            except WorkspaceLocked:
                pass
            else:
                raise AssertionError("duplicate launcher")
            start(b)
            assert fetch(url + "runs/" + view["id"], owner)["pending"] == view["pending"]
        else:
            assert folder == b and not fetch(url + "sessions", owner)
            assert fetch(url + "workspace", owner)["run_counts"] == {}
            other = fetch(url + "workspace/hub", owner)
            assert not other["preferences"]["isolated"] and not other["inbox"]
            assert owner != captured["owner"] and url != captured["url"]
            fetch(url + "sessions", captured["owner"], expect=401)
            fetch(captured["url"] + "sessions", owner, expect=401)
        return SimpleNamespace(returncode=0, poll=lambda: 0)

    with patch.object(studio, "subprocess", SimpleNamespace(Popen=window)):
        start(a)
    print("PASS distinct workspace state, duplicate lock, cross-window denial, pending approval retained")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="Miao workspace ") as tmp:
        exercise(Path(tmp).resolve())
