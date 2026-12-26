"""Two genuine Qwen4 branches compete for the same line in a disposable project."""
import argparse
from hashlib import sha256
from pathlib import Path
import secrets
import subprocess
import tempfile

from coding_check import decide, project, require_edit
from parallel_check import approve_async, expect_run, test_approval, wait


def check(base, manual):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    rates = {"A": 10 + secrets.randbelow(20), "B": 40 + secrets.randbelow(20)}
    (repo / "fee.py").write_bytes(b"RATE = 0\n")
    tests = ("import unittest\nfrom fee import RATE\n\nclass Fee(unittest.TestCase):\n"
             f"    def test_rate(self): self.assertIn(RATE, {list(rates.values())})\n").encode()
    (repo / "test_fee.py").write_bytes(tests)
    tasks = [{"id": key, "text": f"提交费率备选方案 {key}。仅修改 fee.py，把 RATE = 0 改成 RATE = {rate}。"
              "先用 read_file 读取，再用 edit_files，expected_sha256 填 read。保持空格和换行，禁止修改测试。"
              "系统自动验证，验证后简短报告。"} for key, rate in rates.items()]
    with project(base) as api:
        assert "qwen4" in api("models")
        group = api("parallel", {"title": "两种互斥费率方案，最终只保留用户选择的一个版本",
                                 "message_id": "fee", "tasks": tasks, "max_reworks": 0})
        path = "parallel/" + group["id"]
        for name in ("edit_files", "bg_start"):
            group = wait(api, group, lambda g: all(t["state"] == "waiting" and t["pending"] == name
                                                    for t in g["tasks"]))
            for task in group["tasks"]:
                run = expect_run(api, group, task, name)
                work = Path(run["isolation"]["workspace"])
                assert work.resolve().is_relative_to(base.resolve() / "isolations" / run["id"])
                new = f"RATE = {rates[task['id']]}\n"
                if name == "edit_files":
                    require_edit(run, work, {"fee.py": new})
                else:
                    assert (work / "fee.py").read_bytes() == new.encode()
                    assert (work / "test_fee.py").read_bytes() == tests
                    test_approval(run)
                approve_async(api, run)
        group = wait(api, group, lambda g: g["state"] == "ready_to_merge")
        preview = api(path + "/diff")
        assert preview["conflicts"] == ["fee.py"]
        file, = preview["files"]
        assert not file["diff"] and {v["agent"] for v in file["variants"]} == rates.keys()
        block, = file["blocks"]
        assert block["conflict"] and block["merged"] is None and block["base"] == "RATE = 0\n"
        assert block["variants"] == {key: f"RATE = {rate}\n" for key, rate in rates.items()}
        api(path + "/integrate", {}, expect=409)
        api(path + "/integrate", {"resolutions": {"fee.py": "missing"}}, expect=409)
        print("PASS independent variants, conflict, missing and invalid choices rejected")
        selected = secrets.choice(list(rates))
        choice = {"fee.py": selected}
        expected = {"fee.py": f"RATE = {rates[selected]}\n"}
        if manual:
            expected["fee.py"] = block["variants"][selected] + "# reviewed rate\n"
            decision = {"base_sha256": file["base_sha256"], "text": expected["fee.py"],
                        "variants_sha256": {v["agent"]: v["sha256"] for v in file["variants"]}}
            api(path + "/integrate", {"resolutions": {"fee.py": decision | {"base_sha256": "stale"}}}, expect=409)
            choice = {"fee.py": decision}
        group = api(path + "/integrate", {"resolutions": choice})
        group = wait(api, group, lambda g: g["integration"]["state"] == "waiting")
        merge = expect_run(api, group, group["integration"], "edit_files")
        resolutions = merge["pending"]["body"]["binding"]["resolutions"]
        if manual:
            assert resolutions["fee.py"]["merged_sha256"] == sha256(expected["fee.py"].encode()).hexdigest()
        else:
            assert resolutions == choice
        root = Path(merge["isolation"]["workspace"])
        require_edit(merge, root, expected)
        job = decide(api, merge, True)
        test_approval(job)
        assert (root / "fee.py").read_bytes() == expected["fee.py"].encode()
        assert (root / "test_fee.py").read_bytes() == tests
        done = decide(api, job, True)
        assert done["review"]["verdict"] == "pass", done["review"]
        assert api(path)["state"] == "reviewed" and api("changes") == []
        assert (repo / "fee.py").read_bytes() == b"RATE = 0\n"
        assert api(path + "/discard", {})["state"] == "discarded"
        print("PASS", "manual merge" if manual else "file selection", selected,
              "full test, reviewer and discard, source unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--manual", action="store_true")
    with tempfile.TemporaryDirectory(prefix="Miao fee ") as directory:
        check(Path(directory), parser.parse_args().manual)
