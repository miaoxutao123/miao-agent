"""Exercise owner-only joint verification on two disposable local Git repositories."""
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


def commit(root, files):
    root.mkdir(exist_ok=True)
    if not (root / ".git").exists():
        git(root, "init", "--template=", "-q", "-b", "main")
    for path, data in files.items():
        (root / path).write_text(data, encoding="utf8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "temporary integration fixture")


def fixtures(profile, value):
    if profile == "go":
        common = {"go.mod": "module demo.local/sum\n\ngo 1.21\n",
                  "sum.go": f"package sum\nfunc Add(n int) int {{ return n + {value} }}\n",
                  "sum_test.go": 'package sum\nimport "testing"\nfunc TestValue(t *testing.T) { if Add(2)!=3 { t.Fail() } }\n'}
        consumer = {"go.mod": "module demo.local/consumer\n\ngo 1.21\n\nrequire demo.local/sum v0.0.0\nreplace demo.local/sum => ./upstream\n",
                    "api_test.go": 'package consumer\nimport ("testing"; "demo.local/sum")\nfunc TestAPI(t *testing.T) { if sum.Add(3)!=4 { t.Fail() } }\n'}
    else:
        common = {"lib.py": f"def add(n): return n + {value}\n",
                  "test_lib.py": "from unittest import TestCase\nfrom lib import add\n"
                                 "class Case(TestCase):\n    def test_api(self): self.assertEqual(add(2),3)\n"}
        consumer = {"test_api.py": "from unittest import TestCase\nfrom pathlib import Path\nfrom upstream.lib import add\n"
                                  "class Case(TestCase):\n    def test_api(self):\n"
                                  "        self.assertFalse(Path('upstream/.git').exists())\n"
                                  "        self.assertEqual(add(3),4)\n"}
    return common, consumer


def run(base, profile):
    up, down, state = base / "library", base / "consumer", base / "state"
    state.mkdir()
    common, consumer = fixtures(profile, 1)
    commit(up, common)
    commit(down, consumer)
    catalog = base / "catalog.sqlite"
    Catalog(catalog).remember(up)
    ag, gw = port(), port()
    while ag == gw:
        gw = port()
    cfg = json.loads((ROOT / "gateway/config.example.json").read_bytes())
    cfg["listen"] = f"127.0.0.1:{gw}"
    config = state / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf8")
    owner = secrets.token_urlsafe(32)
    hub = f"http://127.0.0.1:{ag}/v1/workspace/hub"
    joint = hub.removesuffix("hub") + "joint"
    env = {k:v for k,v in os.environ.items() if k.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP"}}
    env.update(MIAO_DAEMON_TOKEN=owner, MIAO_PORT=str(ag), PYTHONUTF8="1")
    plan = dict(action="plan", upstream=profile, downstream=profile)

    def cli(*args):
        output = subprocess.check_output([sys.executable, "-m", "miao.cli", "joint", *args],
                                         cwd=ROOT / "agentflow", env=env, timeout=300)
        return json.loads(output)

    with services(down, state, config, cfg, owner, port=ag, catalog=catalog):
        fetch(joint, owner, plan, expect=409)
        item, = [row for row in fetch(hub, owner)["recent"] if not row["current"]]
        pin = {"action":"pin", "id":item["id"]}
        assert fetch(hub, owner, pin)["dependency_status"]["state"] == "ready"
        first = cli("plan", "--upstream", profile, "--downstream", profile)
        assert first["state"] == "planned" and not (down / "upstream").exists()
        action = dict(action="run", id=first["id"])
        fetch(joint, owner, action, expect=400)
        good = cli("run", first["id"], "--confirm")
        assert good["valid"] and len(good["stages"]) == 2, good
        assert good["stages"][0]["source"] == good["stages"][1]["dependency"]
        fetch(joint, owner, action | {"confirm":True}, expect=409)
        assert not (down / "upstream").exists()
        assert all(not git(p, "status", "--porcelain") for p in (up, down))
    with services(down, state, config, cfg, owner, port=ag, catalog=catalog):
        assert cli("verify", first["id"])["valid"]
        later = fetch(joint, owner, plan)
        commit(up, fixtures(profile, 2)[0])
        assert fetch(hub, owner)["dependency_status"]["state"] == "changed"
        stale = fetch(joint, owner, {"action":"verify", "id":first["id"]})
        assert not stale["current"] and not stale["valid"]
        fetch(joint, owner, {"action":"run", "id":later["id"], "confirm":True}, expect=409)
        fetch(hub, owner, pin)
        retry = fetch(joint, owner, plan)
        bad = fetch(joint, owner, {"action":"run", "id":retry["id"], "confirm":True}, timeout=280)
        assert len(bad["stages"]) == 1 and bad["state"] == "failed", bad
        assert not bad["stages"][0]["passed"] and not (down / "upstream").exists()
    return {"schema":"miao.joint.v1", "profile":profile, "complete":good, "drift_invalidated":not stale["valid"],
            "restarted":True, "upstream_failure":bad}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miao-joint20-") as tmp:
        result = run(Path(tmp).resolve(), "go" if args.go else "python_unittest")
    if args.output:
        args.output.write_text(json.dumps(result, indent=2), encoding="utf8")
    print("PASS", result["profile"], "confirmation, dependency handoff, replay, restart, drift, failed upstream")
