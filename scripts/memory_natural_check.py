"""Measure evidence retrieval on cmark-gfm 0.29.0.gfm.14. --strata only rewrites empty lexical searches locally."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from memory_check import Store, _read, encode

API = "src/cmark-gfm.h"
EXT = "src/cmark-gfm-extension_api.h"
GFM = "extensions/cmark-gfm-core-extensions.h"
DOC = "README.md"
SOURCES = {
    API: "6502e5b58a822af20e2540819fb2c05cfcd8446c1c837881892da57f29d3cd88",
    EXT: "58f47cef48d08915d51ed37990b60e7fe96af33c5d726e8654cc3770a5f62476",
    GFM: "0430e1348124d7f84576ec626ef8d49d38f5b41bd1ea7708dca5967b5e49cfae",
    DOC: "7beb500a5a7e9a996fcc91db8d5c2aa2a1b211be5531c9d7b64c09dde663c17b",
}

# Reviewed answer lines. All are required; never pass these coordinates to the retriever.
QUESTIONS = [
    ("Do I need re2c when building from an unmodified release with cmake?", [(DOC, 77)]),
    ("从 Linux 交叉编译 Windows DLL 应该用什么编译器？生成的 binary 在哪里？", [(DOC, 151), (DOC, 155)]),
    ("How are raw HTML and unsafe links replaced, and when is a sanitizer recommended?", [(API, 718), (DOC, 171)]),
    ("What's the right way to give all arena memory back to the operating system?", [(API, 123)]),
    ("When walking the AST, can I wait for an exit event before modifying a leaf?", [(API, 275)]),
    ("Why does the parser report different byte and column offsets when there are tabs?", [(EXT, 435)]),
    ("If I register a syntax extension with a plugin, who owns it and can I still free it?", [(EXT, 169)]),
    ("For a node outside an ordered list, what starting number does the library return?", [(API, 399)]),
    ("读取 image 的 URL 时，空字符串和 NULL 分别是什么意思？", [(API, 446)]),
    ("How can I mark the first table row as a header rather than changing the column count?", [(GFM, 35)]),
    ("How do I set table alignments and render them with style attributes?", [(GFM, 27), (API, 762)]),
    ("How do I mark a tasklist item as completed and detect an error?", [(GFM, 45)]),
    ("How do I handle invalid UTF-8 sequences before parsing input?", [(API, 735)]),
    ("渲染时 softbreak 分别怎么转为 hard line breaks 和 spaces？", [(API, 705), (API, 723)]),
    ("怎样取消节点与树的关联，同时保留节点占用的内存？", [(API, 512)]),
]


def ranges(path, data):
    # Pin API comments with declarations and README paragraphs that fit the normal memory limit.
    lines = data.decode().splitlines()
    i = 0
    while i < len(lines):
        if not lines[i] or (path.endswith(".h") and not lines[i].startswith("/**")):
            i += 1
            continue
        start = i + 1
        if path.endswith(".h"):
            while "*/" not in lines[i]:
                i += 1
        while i < len(lines) and lines[i]:
            i += 1
        if len("\n".join(lines[start-1:i]).encode()) <= 2048:
            yield start, i


def covers(row, target):
    path, line = target
    return row["path"] == path and row["sha256"] == SOURCES[path] and row["start"] <= line <= row["end"]


async def run(repo, base, gateway=None):
    tree = base / "project"
    cards = []
    for path, digest in SOURCES.items():
        data = _read(repo, path)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"expected unmodified cmark-gfm 0.29.0.gfm.14: {path}")
        copy = tree / path
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
        for start, end in ranges(path, data):
            cards.append({"key": f"note-{len(cards)}", "path": path, "start": start, "end": end, "sha256": digest})
    state = base / "flow.db"
    owner = Store(state, tree, "natural")
    try:
        for card in cards:
            await owner.memory.save(card)
    finally:
        owner.db.close()

    reopened = Store(state, tree, "natural")
    memory = reopened.memory
    results = []
    if gateway:
        from miao.engine import Engine
        engine = Engine(reopened, gateway, None)
    try:
        for query, expected in QUESTIONS:
            assert all(any(covers(r, target) for r in cards) for target in expected), query
            notes = await memory.recall(query)
            expansion = None
            if not notes and gateway:
                response = await engine.search_memory(query)
                expansion = response["expansion"]
                notes = await memory.recall(query + " " + expansion["terms"])
            assert len(notes) <= 4 and len(encode(notes).encode()) <= 4096
            ranks = [next((i for i, row in enumerate(notes, 1) if covers(row, target)), None)
                     for target in expected]
            results.append({"question": query, **({"expansion": expansion} if expansion else {}), "required": [f"{p}:{line}" for p, line in expected],
                            "ranks": ranks, "all_found": all(ranks),
                            "returned": [f"{n['path']}:{n['start']}-{n['end']}" for n in notes]})

        # Modify one source in the private tree and query again. Retain evidence from other files.
        changed = tree / API
        changed.write_bytes(changed.read_bytes() + b"\n")
        stale = 0
        for offset in range(0, len(cards), 100):
            for note in (await memory.list(offset=offset))["items"]:
                if note["path"] == API:
                    assert note["reason"] == "source_changed" and "text" not in note
                    stale += 1
                else:
                    assert note["state"] == "current"
        assert stale == sum(card["path"] == API for card in cards)
        removed, preserved, displaced = 0, 0, 0
        for row in results:
            notes = await memory.recall((row["question"] + " " + row.get("expansion", {}).get("terms", "")).strip())
            assert all(n["path"] != API for n in notes)
            current = {f"{n['path']}:{n['start']}-{n['end']}" for n in notes}
            for before in row["returned"]:
                if before.startswith(API + ":"):
                    removed += 1
                elif before in current:
                    preserved += 1
                else:
                    displaced += 1
        assert removed and preserved
        assert memory.forget({"all": True}) == {"deleted": len(cards)}
        assert (await memory.list())["total"] == 0
    finally:
        reopened.db.close()
    ranks = [rank for row in results for rank in row["ranks"]]
    return {"mode": "strata" if gateway else "offline", "expansions": sum("expansion" in r for r in results), "source": "cmark-gfm-0.29.0.gfm.14", "source_sha256": SOURCES,
            "notes": len(cards), "questions": len(results), "top1_any": sum(1 in r["ranks"] for r in results),
            "top4_any": sum(any(r["ranks"]) for r in results), "top4_all": sum(r["all_found"] for r in results),
            "required_lines": len(ranks), "found_lines": sum(bool(r) for r in ranks),
            "changed_source": API, "stale_notes": stale, "filtered_hits": removed,
            "preserved_hits": preserved, "displaced_hits": displaced,
            "reopened": True, "cleared": True, "cases": results}


async def execute(args, base):
    from repository_check import review_gateway
    async with review_gateway(args.strata) as gateway:
        return await run(args.repo.resolve(strict=True), base, gateway)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strata", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with Python assertions enabled")
    with tempfile.TemporaryDirectory(prefix="Miao natural ") as temp:
        report = asyncio.run(execute(args, Path(temp).resolve()))
    print(encode({k: v for k, v in report.items() if k not in {"source_sha256", "cases"}}))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
