"""Read-only Windows app inspection of a reviewed, unpublished parallel group."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from coding_check import project
from parallel_check import fixture, reviewed

ROOT = Path(__file__).resolve().parents[1]


def app_command(api, shots, flag, **values):
    env = {k: os.environ[k] for k in os.environ
           if not k.upper().startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))}
    env.update(MIAO_DAEMON_TOKEN=api.owner, MIAO_PORT=str(api.port), **values,
               MIAO_APP_EXE=str(ROOT / "bin/miao-app.exe"))
    if shots:
        out = Path(shots).resolve()
        out.mkdir(parents=True, exist_ok=True)
        env["MIAO_APP_SHOTS"] = str(out)
    subprocess.run(["node", str(ROOT / "desktop/test.mjs"), "--native", flag],
                   cwd=ROOT, env=env, check=True, timeout=230)


def inspect_app(api, group, shots=None):
    assert group["state"] == "reviewed"
    assert not group["integration"]["published"] and not api("changes")
    assert [t["id"] for t in group["tasks"]] == ["A1", "A2", "A3"]
    assert [t["verdict"] for t in group["tasks"]] == ["pass"] * 3
    app_command(api, shots, "--parallel", MIAO_PARALLEL_GROUP=group["id"])
    assert api("parallel/" + group["id"])["state"] == "reviewed" and not api("changes")
    assert not any(e["kind"] == "publication" for e in api("runs/" + group["integration"]["run_id"] + "/events"))
    print("PASS desktop inspected the DAG, approved branches, merged diff and quality without publishing", flush=True)


def check(base, shots, plan=False):
    repo = base / "repo"
    body, expected = fixture(repo)
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    with project(base) as api:
        assert "qwen4" in api("models")
        if plan:
            from parallel_tui_check import inspect_plan
            goal = ("将区域配额拆为两个互不依赖的实现任务，分别保留路径和目标值。"
                    f"修改 north.py 为 {expected['north.py'].strip()}。修改 south.py 为 {expected['south.py'].strip()}。"
                    "不要编辑测试和其他文件。")
            assert not api("parallel") and not api("sessions")
            app_command(api, shots, "--plan", MIAO_PLAN_GOAL=goal)
            inspect_plan(api, goal, shots)
            assert not api("parallel") and not api("changes") and not api("sessions")
        else:
            group = reviewed(base, api, body, expected)
            inspect_app(api, group, shots)
        assert all((repo / name).read_bytes() == text for name, text in original.items())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--plan", action="store_true", help="preview and edit plans in both clients without starting tasks")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao desktop parallel ") as folder:
        check(Path(folder), args.shots, args.plan)
