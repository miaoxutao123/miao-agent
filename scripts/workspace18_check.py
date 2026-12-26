"""Open the real desktop against a disposable Git working tree and offline model gateway."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from demo import ROOT, fetch, port
from local import services

sys.path.insert(0, str(ROOT / "agentflow"))
from miao.isolation import git
from miao.workspace_hub import Catalog


def run(base, shots, worktree=False):
    work = base / "work"
    state = base / "state"
    work.mkdir()
    state.mkdir()
    git(work, "init", "--template=", "-q", "-b", "main")
    owned = work / "README.md"
    content = b"temporary checkout\n"
    owned.write_bytes(content)
    git(work, "add", "README.md")
    git(work, "commit", "-m", "initial")
    head = git(work, "rev-parse", "HEAD").decode().strip()
    ag, gw = port(), port()
    while ag == gw:
        gw = port()
    cfg = json.loads((ROOT / "gateway/config.example.json").read_text(encoding="utf8"))
    cfg["listen"] = f"127.0.0.1:{gw}"
    config = state / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf8")
    owner = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{ag}/v1/"
    catalog = base / "index.sqlite"
    with services(work, state, config, cfg, owner, port=ag, catalog=catalog):
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_", "KIMI_"))}
        env.update(MIAO_DAEMON_TOKEN=owner, MIAO_PORT=str(ag), MIAO_BRANCH_HEAD=head)
        if shots:
            shots.mkdir(exist_ok=True, parents=True)
            env["MIAO_APP_SHOTS"] = str(shots.resolve())
        args = ["--worktree"] if worktree else []
        subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", "--branches", *args],
                       env=env, cwd=ROOT, check=True, timeout=110)
        hub = fetch(url + "workspace/hub", owner)
        branches = {"main", "feature/limits"}
        if worktree:
            branches.add("feature/desk")
            other, = [row for row in hub["git"]["worktrees"] if not row["current"]]
            tree = Path(other["path"]).resolve()
            assert tree.parent == base and tree != work and (tree / "README.md").read_bytes() == content
            assert other["branch"] == "feature/desk" and hub["dependency"] is None
            print("PASS separate Git worktree, upstream pin and unpin")
        assert hub["git"]["branch"] == "main" and set(hub["git"]["branches"]) == branches
        assert hub["instructions"] == "保持命名风格，新增逻辑必须补充单元测试。"
        switch = dict(action="branch", branch="feature/limits", create=False, head=head)
        owned.write_bytes(b"local edit")
        fetch(url+"workspace/hub", owner, switch, expect=409)
        assert owned.read_bytes() == b"local edit"
        owned.write_bytes(content)
        pending = fetch(url+"sessions/demo/messages", owner, {"message_id":"x","text":"demo"})
        assert pending["state"] == "waiting"
        assert next(p for p in Catalog(catalog).recent(work) if p["current"])["pending"] == 1
        fetch(url+"workspace/hub", owner, switch, expect=409)
        assert fetch(url+"workspace/hub", owner)["git"]["branch"] == "main"
        assert fetch(url+"runs/"+pending["id"], owner)["pending"] == pending["pending"]
    item, = [p for p in Catalog(catalog).recent(work) if p["current"]]
    assert item["pending"] == 1 and item["observed_at"]
    print("PASS native Git workflow, persisted owner note, pending summary and dirty/active refusal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--worktree", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao projects ") as directory:
        run(Path(directory).resolve(), args.shots, args.worktree)
