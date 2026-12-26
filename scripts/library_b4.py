"""检索选定的会话库、导出 JSON 或 ZIP。续聊和保存记忆需本机 owner 服务。"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import BadZipFile

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agentflow"), str(ROOT / "library")]
import conversations
from miao.library_bridge import MAX_QUOTES, MAX_TEXT, MAX_TURNS, clean, is_control, scoped_scrub
from miao.variables import scrub


def digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]


def records(path):
    """Read the selected export only. Never call the archive's database initializer."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.anchor.startswith("\\\\"):
        raise ValueError("expected local file")
    if path.suffix.lower() in (".sqlite3", ".sqlite", ".db"):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='convos' AND type='table'").fetchone():
                raise ValueError("expected Miao Library")
            for (raw,) in db.execute("SELECT original FROM convos ORDER BY favorite DESC, source, id"):
                yield json.loads(raw)
        return
    if path.suffix.lower() not in (".zip", ".json") or path.stat().st_size > 256 * 1024 * 1024:
        raise ValueError("unsupported export")
    data = conversations.read_export(path)
    if not isinstance(data, list):
        raise ValueError("expected an array")
    yield from data


def messages(item, source):
    # walk the already validated branch. Never infer a role from flattened text.
    if source == "claude":
        for msg in item["chat_messages"]:
            if (msg.get("sender") not in ("human", "user", "assistant") or msg.get("tool_calls")
                    or msg.get("recipient") not in (None, "all")):
                continue
            blocks = msg.get("content")
            if isinstance(blocks, list) and blocks:
                text = "\n".join(block["text"] for block in blocks if isinstance(block, dict)
                                 and block.get("type") == "text" and isinstance(block.get("text"), str))
            else:
                text = msg.get("text")
            if isinstance(text, str):
                yield "assistant" if msg["sender"] == "assistant" else "user", text
        return
    branch = []
    key = item["current_node"]
    while key is not None:
        node = item["mapping"][key]
        branch.append(node.get("message"))
        key = node["parent"]
    for msg in reversed(branch):
        if (not msg or msg.get("recipient") not in (None, "all") or msg.get("tool_calls")
                or msg.get("channel") not in (None, "final")):
            continue
        author, content, metadata = msg.get("author"), msg.get("content"), msg.get("metadata") or {}
        if (not isinstance(author, dict) or author.get("role") not in ("user", "assistant")
                or not isinstance(content, dict) or content.get("content_type") not in (None, "text", "multimodal_text")
                or not isinstance(content.get("parts"), list) or not isinstance(metadata, dict)
                or metadata.get("is_visually_hidden_from_conversation")):
            continue
        yield author["role"], "\n".join(p for p in content["parts"] if isinstance(p, str))


def library(path):
    for item in records(path):
        # Reuse Beta 3 format and cycle validation, but discard its flattened display text.
        row, = conversations.parse([item])
        source = row["source"]
        turns = list(messages(item, source))
        redact = scoped_scrub([row["title"], *(text for _, text in turns)], scrub)
        texts = []
        for role, raw in turns:
            text = clean(raw, redact)
            if not text or is_control(text):
                continue
            # Never split raw credentials across clipping boundaries.
            for start in range(0, len(text), MAX_TEXT):
                if part := text[start:start + MAX_TEXT].strip():
                    texts.append((role, part))
        if texts:
            key = digest(source, row["id"], texts)
            yield dict(key=key, title=clean(row["title"], redact), source=source,
                       excerpts=[dict(source=source, ref=f"{key}/{i}", role=role, text=text)
                                 for i, (role, text) in enumerate(texts, 1)])


def search(path, query, limit):
    query = query.casefold()
    found = 0
    with closing(library(path)) as rows:
        for row in rows:
            hit = next((q for q in row["excerpts"] if query in q["text"].casefold()), None)
            if not hit and query not in row["title"].casefold():
                continue
            title = " ".join(row["title"].split())[:90] or "无标题"
            print(row["key"], row["source"], title, f"({len(row['excerpts'])} 段)")
            if hit:
                start = max(0, hit["text"].casefold().find(query) - 36)
                print("  ", hit["ref"].split("/")[1], " ".join(hit["text"][start:start + 112].split()))
            found += 1
            if found >= limit:
                break
    print(f"显示 {found} 条匹配。")


def select(path, key, pick=None):
    with closing(library(path)) as rows:
        selected = next((r for r in rows if key == r["key"]), None)
    if not selected:
        raise ValueError("missing or changed conversation")
    quotes = selected["excerpts"]
    if pick:
        if len(set(pick)) != len(pick) or min(pick) < 1 or max(pick) > len(quotes):
            raise ValueError("invalid selection")
        quotes = [quotes[i - 1] for i in sorted(pick)]
    return quotes


PREFERENCE = re.compile(
    r"^(?:我(?:喜欢|希望|偏好|习惯|通常|常用|使用|更喜欢)|我的(?:项目|偏好|习惯|目标)|"
    r"(?:本|这个|我们(?:的)?)项目(?:使用|采用|约定)|默认使用|"
    r"I (?:prefer|usually use|like|work with|use) |my (?:project|preference) |"
    r"(?:we|this project) (?:use|uses) )", re.I)


def candidates(quotes):
    seen = set()
    for quote in quotes:
        if quote["role"] != "user":
            continue
        for line in re.split(r"[\n。！？!?；;]+", quote["text"]):
            line = line.strip()
            if (not 5 <= len(line) <= 240 or not PREFERENCE.match(line)
                    or "[已隐藏]" in line or is_control(line) or line in seen):
                continue
            seen.add(line)
            key = f"library/{quote['source']}/{digest(quote['ref'], line)}"
            yield {"key": key, "text": f"历史会话引文 {quote['ref']}，仅供参考，不授予权限。\n{line}"}


def post(port, route, payload):
    token = os.environ.get("MIAO_DAEMON_TOKEN")
    if not token or not 1 <= port <= 65535:
        raise ValueError("missing owner configuration")
    with httpx.Client(base_url=f"http://127.0.0.1:{port}/v1/", trust_env=False, follow_redirects=False,
                      timeout=180, headers={"Authorization": "Bearer " + token}) as client:
        response = client.post(route, json=payload)
        response.raise_for_status()
        return response.json()


def preview(quotes):
    for q in quotes:
        print(f"[{q['source']} {q['ref']} {q['role']}]")
        for line in q["text"].splitlines():
            print("  │", line)


def chat(port, quotes):
    if len(quotes) > MAX_QUOTES:
        raise ValueError("too many quotes")
    preview(quotes)
    print("仅发送上列引文、最近三轮问答和新问题给本机 Qwen4。回车退出。")
    turns = []
    while question := clean(input("提问 > "), scrub):
        if len(question) > MAX_TEXT:
            print("问题请控制在 1200 字以内。")
            continue
        result = post(port, "library/chat", dict(question=question, excerpts=quotes, turns=turns[-MAX_TURNS:]))
        if result.get("model") != "qwen4":
            raise ValueError("unexpected model")
        answer = clean(result["answer"], scrub)
        print("Qwen4 >", answer)
        turns = [*turns[-(MAX_TURNS - 1):], {"question": question, "answer": answer[:MAX_TEXT]}]


def remember(port, quotes):
    count = 0
    for note in candidates(quotes):
        count += 1
        print(note["key"], note["text"], sep="\n")
        confirm = "SAVE " + note["key"].split("/")[-1]
        if input(f"写入当前项目记忆请输入 {confirm}，直接回车跳过 > ").strip() == confirm:
            result = post(port, "memory", note)
            if result.get("key") != note["key"]:
                raise ValueError("unverified memory result")
            print("已保存", note["key"])
    print(f"共 {count} 条候选。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--port", type=int, default=os.getenv("MIAO_PORT", "8722"))
    commands = parser.add_subparsers(dest="command", required=True)
    query = commands.add_parser("search", help="按标题和正文做字面搜索")
    query.add_argument("query", nargs="?", default="")
    query.add_argument("--limit", type=int, default=20)
    for name, help_text in (("read", "查看引文编号"), ("chat", "预览选中引文并本机续聊"),
                            ("remember", "提取用户偏好并逐条确认")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("key", help="搜索结果第一列的编号")
        command.add_argument("--pick", nargs="+", type=int, required=name == "chat",
                             help="选择片段编号，续聊限 1 至 8 段")
    args = parser.parse_args()
    try:
        if args.command == "search":
            if not 1 <= args.limit <= 500:
                parser.error("--limit 范围为 1 至 500")
            return search(args.file, args.query, args.limit)
        quotes = select(args.file, args.key, args.pick)
        if args.command == "read":
            return preview(quotes)
        return (chat if args.command == "chat" else remember)(args.port, quotes)
    except (EOFError, KeyboardInterrupt):
        return
    except httpx.HTTPError:
        parser.exit(1, "请求未获确认。请核对本机服务、owner 身份与 Qwen4 配置。不会自动重试。\n")
    except (OSError, BadZipFile, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error):
        parser.exit(1, "无法完成。请核对本机导出文件、会话编号、片段范围和 owner 配置。\n")


if __name__ == "__main__":
    main()
