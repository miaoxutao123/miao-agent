"""Replay source reads through real Store checkpoints. Only --strata enables local tokenization and one probe."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
from time import perf_counter

from repository_check import review_gateway
from miao.clients import encode
from miao.compact import byte_size
from miao.engine import Engine
from miao.store import Store, uid


SUFFIXES = {".c", ".h", ".inc", ".cpp", ".go", ".py", ".rs", ".js", ".ts", ".md", ".txt", ".re"}
SESSION = "long-source"


def corpus(root):
    """Read code and documentation, never run the source tree."""
    if root is None:
        for i in range(90):
            yield f"module{i}.py", f"def size_{i}(items):\n    return sum(len(item) for item in items)\n" * 320
        return
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if (path.suffix not in SUFFIXES or any(n.startswith(".") or n in {"node_modules", "target", "build"}
                                              for n in relative.parts)
                or not path.is_file() or not path.resolve().is_relative_to(root) or path.stat().st_size > 1_048_576):
            continue
        try:
            text = path.read_bytes().decode()
        except UnicodeDecodeError:
            continue
        if text and "\x00" not in text:
            yield relative.as_posix(), text


def turns(files, passes, values):
    # Split at source character offsets. These are synthetic recorded reads, not tool dispatches.
    chunks = [(name, text[offset:offset + 16384], sha256(text.encode()).hexdigest())
              for name, text in files for offset in range(0, len(text), 16384)] * passes
    if len(chunks) < 20:
        raise ValueError("choose a larger source directory or more passes")
    goals = {0: "本次任务是移植项目，入口编号=" + values["first"],
             2: "约束：兼容编号=" + values["constraint"],
             len(chunks) // 4: "组件 BRIDGE_TABLE 的映射编号=" + values["middle"],
             (len(chunks) - 1) // 2: "部署编号=" + values["recent"]}
    for i in range(0, len(chunks), 2):
        calls, results = [], []
        for slot, (name, text, digest) in enumerate(chunks[i:i + 2]):
            key = f"r{i}_{slot}"
            calls.append({"id": key, "name": "read_file", "arguments": {"path": name}})
            outcome = {"status": "ok", "result": {"sha256": digest, "text": text}}
            results.append({"role": "tool", "tool_call_id": key, "content": encode(outcome)})
        yield [{"role": "user", "content": goals.get(i // 2, f"读取第 {i // 2} 组文件")},
               {"role": "assistant", "content": "", "tool_calls": calls}, *results,
               {"role": "assistant", "content": "已检查源码片段。"}]


def paired(history):
    expected = [c["id"] for msg in history for c in msg.get("tool_calls", [])]
    replies = [m["tool_call_id"] for m in history if m["role"] == "tool"]
    return expected == replies


async def run(root, args):
    files = list(corpus(args.source.resolve() if args.source else None))
    signature = sha256(encode(files).encode()).hexdigest()
    values = {key: sha256((signature + key).encode()).hexdigest()[:8].upper()
              for key in ("first", "constraint", "middle", "recent")}
    report = {"mode": "strata" if args.strata else "offline", "source_sha256": signature, "files": len(files),
              "source_bytes": sum(len(s.encode()) for _, s in files), "passes": args.passes,
              "byte_budget": args.budget, "history": "replayed source reads with four synthetic user facts"}
    start = perf_counter()
    store = Store(root / "history.db", root, "stress")
    original, size = [], 0
    chunks, cuts, inputs, outputs = [], [], [], []
    pairs = previews = raw_bytes = 0
    async with review_gateway(args.strata) as gateway:
        async def count(batch):
            if not gateway:
                return len(re.findall(r"[a-zA-Z_]+|[0-9]+|\S", encode(batch)))
            measured = await gateway.measure(uid(), "model:qwen4", batch, [])
            assert measured["count_method"] == "strata" and measured["model"] == "qwen4"
            report["window_tokens"] = measured["window_tokens"]
            return measured["input_tokens"]

        for i, turn in enumerate(turns(files, args.passes, values)):
            length = byte_size(turn)
            raw_bytes += length
            if size + length > 100000 and original:
                chunks.append(await count(original))
                original, size = [], 0
            original.extend(turn)
            size += length
            rid, _ = store.create(SESSION, str(i), turn[0]["content"], "role:main")
            with store.db:
                for msg in turn[1:-1]:
                    store.event(rid, "message", msg)
            # Project before the final answer while the latest call group is still active.
            history, info = store._project(SESSION, rid, args.budget, False)
            assert paired(history) and history[-len(turn) + 1]["role"] == "user"
            assert history[-len(turn) + 2] == turn[1]
            pairs += len(turn) - 3
            previews += sum(bool(json.loads(m["content"]).get("truncated")) for m in history[-len(turn) + 3:])
            inputs.append(info["before_bytes"])
            outputs.append(info["after_bytes"])
            if info["compacted"]:
                assert not cuts or cuts[-1] < info["through_seq"]
                cuts.append(info["through_seq"])
            with store.db:
                store.event(rid, "message", turn[-1])
                store.state(rid, "completed")
        if original:
            chunks.append(await count(original))
        store.db.close()
        store = Store(root / "history.db", root, "stress")
        question = ("仅根据历史中的用户记录，按入口编号、兼容编号、BRIDGE_TABLE 的映射编号、部署编号的顺序"
                    "回答四个编号。各为八位十六进制字符串，空格分隔，不调用工具，不解释。")
        rid, _ = store.create(SESSION, "probe", question, "model:qwen4")
        history, info = store.project_candidate(store.run(rid), args.budget)
        assert paired(history) and len(cuts) > 1 and previews > 0
        projected = encode(history)
        report.update(turns=len(inputs), tool_pairs=pairs, previews=previews,
                      raw_history_bytes=raw_bytes, largest_projected_bytes=max(outputs), projected_bytes=byte_size(history),
                      max_incremental_input_bytes=max(inputs), checkpoints=len(cuts), restarted=True,
                      query_excerpts=len(info["recalled_sources"]), chunks=len(chunks),
                      projected_facts={k: v in projected for k, v in values.items()})
        if gateway:
            report["history_tokens_chunk_sum"] = sum(chunks)
            engine = Engine(store, gateway, None, context_bytes=args.budget, context_tokens=args.tokens)
            result = await engine.advance(rid)
            budget = store.last(rid, "context_budget") or {}
            model = store.last(rid, "model") or {}
            got = re.findall(r"\b[A-F0-9]{8}\b", result.get("answer", "").upper())
            report.update(model=model.get("model"), state=result["state"], measured_tokens=budget.get("input_tokens"),
                          before_token_fit=budget.get("before_tokens"), usage=model.get("usage"),
                          recalled={k: v in got for k, v in values.items()}, exact_order=got == list(values.values()))
        else:
            report["history_lexical_units"] = sum(chunks)
        store.db.close()
    report["elapsed_s"] = round(perf_counter() - start, 3)
    report["passed"] = (all(report["projected_facts"].values()) and report["query_excerpts"] > 0
                        and (not args.strata or report["exact_order"] and report["model"] == "qwen4"))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="reviewed public source root; default is synthetic")
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--budget", type=int, default=24576, help="history byte budget")
    parser.add_argument("--tokens", type=int, default=8192, help="local model window cap including output")
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (not __debug__ or not 1 <= args.passes <= 10 or not 1024 <= args.budget <= 512000
            or args.tokens < 2049 or args.output.suffix != ".json"):
        parser.error("invalid test profile")
    with tempfile.TemporaryDirectory(prefix="Miao history ") as folder:
        result = asyncio.run(run(Path(folder), args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(encode(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
