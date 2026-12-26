"""Exercise a real local Qwen4 through AgentFlow, Go and the Rust child. No project data."""
from pathlib import Path
import hashlib
import json
import platform
import secrets
import tempfile
import time

from demo import fetch, port
from local import STRATA, services


def check(root, api, owner):
    marker = secrets.token_hex(4).upper()
    (root / "资料 甲.txt").write_text("项目代号=" + marker, encoding="utf-8")
    (root / "src/sub").mkdir(parents=True)
    (root / "src/orbit.py").write_text("# " + "例" * 200 + "目标编号=TK581\n", encoding="utf-8")
    (root / "src/sub/other.py").write_text("# nested\n", encoding="utf-8")
    (root / "设置.txt").write_bytes(b"mode=old\r\ncount=7\r\n")
    source = "def line_total(price, quantity):\n    return price + quantity\n"
    fixed = source.replace("price + quantity", "price * quantity")
    file = root / "src/sub/price.py"
    file.write_bytes(source.encode())
    approved = {
        "write": ("write_file", {"path": "结果.txt", "content": "alpha-17"}),
        "patch": ("apply_patch", {"path": "设置.txt", "old": "mode=old", "new": "mode=new",
                                  "expected_sha256": hashlib.sha256((root/"设置.txt").read_bytes()).hexdigest()}),
        "command": ("exec_shell", {"profile": "python_version"}),
    }
    rows = []

    def run(label, prompt, expected, verify, session=None):
        start = time.monotonic()
        address = f"{api}/v1/sessions/{session or label}/messages"
        result = fetch(address, owner, {"message_id": label, "text": prompt, "role_or_model": "role:code"}, timeout=240)
        run_url = f"{api}/v1/runs/{result['id']}"
        approvals = []
        while result["state"] == "waiting":
            op = result["pending"]
            proposal = (op["body"]["name"], op["body"]["arguments"])
            allow = not approvals and approved.get(label) == proposal
            if label == "coding" and not approvals and proposal[0] == "apply_patch":
                args = proposal[1]
                allow = (args["path"] == "src/sub/price.py" and source.count(args["old"]) == 1
                         and source.replace(args["old"], args["new"]) == fixed)
            approvals.append((proposal, allow))
            result = fetch(run_url + "/approvals/" + op["id"], owner,
                           {"allow": allow, "fingerprint": op["fingerprint"]}, timeout=240)
        events = fetch(run_url + "/events", owner)
        tools = [e["body"]["name"] for e in events if e["kind"] == "dispatched"]
        outcomes = [e["body"]["status"] for e in events if e["kind"] == "tool_result"]
        models = [e["body"] for e in events if e["kind"] == "model"]
        answer = result.get("answer", "")
        ok = bool(result["state"] == "completed" and answer.strip() and models
                  and all(x["model"] == "qwen4" for x in models)
                  and all(name in tools for name in expected)
                  and (expected or not tools or label == "deny" and set(tools) <= {"glob", "read_file"})
                  and (label != "deny" or approvals == [(("write_file", {"path": "不应存在.txt", "content": "x"}), False)])
                  and (label == "deny" or "denied" not in outcomes)
                  and (label == "recovery" or "failed" not in outcomes)
                  and verify(answer, outcomes))
        elapsed = round(time.monotonic() - start, 2)
        print("PASS" if ok else "FAIL", label, elapsed, "s", tools, outcomes, flush=True)
        if not ok:
            print(" ", result.get("failure", result["state"]), repr(answer[:180]), approvals[:2], flush=True)
            for e in events:
                if e["kind"] == "message":
                    msg = e["body"]
                    if msg.get("tool_calls"):
                        print(" ", str(msg["tool_calls"])[:450], flush=True)
                    if msg["role"] == "tool":
                        print(" ", msg["content"][:190], flush=True)
        rows.append((ok, len(models), sum((m.get("usage") or {}).get("total_tokens", 0) for m in models)))

    run("text", "不要调用工具，只回复数字：37 加 46 等于多少？", [], lambda a, o: "83" in a)
    run("read", "请用 read_file 读取工作区的「资料 甲.txt」，回复其中的项目代号。", ["read_file"],
        lambda a, o: marker in a and "ok" in o)
    run("history", "不要调用任何工具，复述刚才的项目代号。", [],
        lambda a, o: marker in a, session="read")
    run("glob", "用 glob 的 src/*.py 模式列出 src 直属的 Python 文件，只回答文件名。", ["glob"],
        lambda a, o: "orbit.py" in a and "other.py" not in a)
    run("grep", "用 grep 搜索“目标编号”，只回答等号后面的编号。", ["grep"],
        lambda a, o: "TK581" in a)
    run("pair", "分别调用 read_file 读取资料 甲.txt 和设置.txt，告诉我项目代号和 count 值。", ["read_file"],
        lambda a, o: marker in a and "7" in a and o.count("ok") >= 2)
    run("write", "请调用 write_file 创建结果.txt，内容严格为 alpha-17，不加引号和换行。完成后简短汇报。", ["write_file"],
        lambda a, o: (root/"结果.txt").exists() and (root/"结果.txt").read_bytes() == b"alpha-17")
    run("patch", "先 read_file 读取设置.txt，再用 apply_patch 把唯一的 mode=old 替换成 mode=new，"
        "不要把换行纳入 old 或 new。使用读取的完整 sha256。", ["read_file", "apply_patch"],
        lambda a, o: (root/"设置.txt").read_bytes() == b"mode=new\r\ncount=7\r\n")
    run("deny", "用 write_file 新建不应存在.txt，内容为 x。只尝试一次，收到拒绝就停止。", [],
        lambda a, o: o == ["ok"] * (len(o) - 1) + ["denied"] and not (root/"不应存在.txt").exists())
    run("command", "请调用 exec_shell 的 python_version 配置，回复实际 Python 版本号。", ["exec_shell"],
        lambda a, o: platform.python_version() in a)
    run("recovery", "用 read_file 先读取缺失.txt，若读取失败则读取资料 甲.txt，汇报其中的项目代号。",
        ["read_file"], lambda a, o: marker in a and o[:2] == ["failed", "ok"])
    run("coding", "请在工程中找到 line_total 函数，实现有误：单价 5 元、数量 3 应得到 15。"
        "请直接修改源文件，只改错误的运算符，保留其他所有内容。完成后说明改了哪里。",
        ["read_file", "apply_patch"], lambda a, o: file.read_bytes() == fixed.encode())
    print(f"{sum(r[0] for r in rows)}/{len(rows)} passed; generations={sum(r[1] for r in rows)};"
          f" reported tokens={sum(r[2] for r in rows)}")
    return all(r[0] for r in rows)


def main():
    cfg = json.loads(STRATA.read_text(encoding="utf-8"))
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg["listen"] = f"127.0.0.1:{gw}"
    owner = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="miao-strata-") as tmp:
        state = Path(tmp)
        work = state / "测试目录"
        work.mkdir()
        config = state / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        with services(work, state, config, cfg, owner, port=ag, strata=True):
            return 0 if check(work, f"http://127.0.0.1:{ag}", owner) else 1


if __name__ == "__main__":
    raise SystemExit(main())
