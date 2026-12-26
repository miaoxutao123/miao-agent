"""Normalize only the text of a user-selected export. Never execute a tool or follow links."""
import json
from pathlib import Path
from zipfile import ZipFile


def read_export(path):
    """Read selected conversation JSON files in memory, without extracting ZIP entries."""
    path = Path(path)
    if path.suffix.lower() != ".zip":
        return json.loads(path.read_text(encoding="utf-8-sig"))
    result = []
    with ZipFile(path) as archive:
        matches = [x for x in archive.infolist() if Path(x.filename).name.lower() == "conversations.json"]
        if not matches:
            raise ValueError("压缩包中未找到 conversations.json")
        if sum(x.file_size for x in matches) > 256 * 1024 * 1024:
            raise ValueError("JSON 总大小超过 256 MB，请分别选择已导出的 JSON 文件")
        for member in matches:
            data = json.loads(archive.read(member).decode("utf-8-sig"))
            if not isinstance(data, list):
                raise ValueError("会话文件需要 JSON 数组")
            result.extend(data)
    return result


def parse(data):
    if not isinstance(data, list):
        raise ValueError("输入必须是列表")
    results = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("会话元素必须是字典")
        if "uuid" in item:
            results.append(_parse_claude(item))
        elif "id" in item or "conversation_id" in item:
            results.append(_parse_chatgpt(item))
        else:
            raise ValueError("无法识别的会话来源")
    return results


def _parse_claude(item):
    uid = item.get("uuid")
    if not isinstance(uid, str) or not uid:
        raise ValueError("Claude 会话缺少有效 uuid")
    title = item.get("name") or ""
    if not isinstance(title, str):
        title = str(title)
    messages = item.get("chat_messages")
    if not isinstance(messages, list):
        raise ValueError("Claude 会话缺少 chat_messages")
    lines = []
    for msg in messages:
        if not isinstance(msg, dict):
            raise ValueError("Claude 消息格式错误")
        sender = msg.get("sender", "")
        if not isinstance(sender, str):
            sender = str(sender)
        text = msg.get("text")
        if not text:
            content = msg.get("content")
            if isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        t = block.get("text", "")
                        if isinstance(t, str):
                            parts.append(t)
                text = "\n".join(parts)
            else:
                text = ""
        if not isinstance(text, str):
            text = str(text)
        lines.append(f"{sender}: {text}")
    return {"source": "claude", "id": uid, "title": title, "text": "\n".join(lines)}


def _parse_chatgpt(item):
    cid = item.get("id") or item.get("conversation_id")
    if not isinstance(cid, str) or not cid:
        raise ValueError("ChatGPT 会话缺少有效 id")
    title = item.get("title") or ""
    if not isinstance(title, str):
        title = str(title)
    current_node = item.get("current_node")
    if not isinstance(current_node, str) or not current_node:
        raise ValueError("ChatGPT 会话缺少 current_node")
    mapping = item.get("mapping")
    if not isinstance(mapping, dict):
        raise ValueError("ChatGPT 会话缺少 mapping")
    if current_node not in mapping:
        raise ValueError("ChatGPT 当前节点不在 mapping 中")
    chain = []
    visited = set()
    node_id = current_node
    while node_id is not None:
        if node_id in visited:
            raise ValueError("ChatGPT mapping 中存在环")
        visited.add(node_id)
        node = mapping.get(node_id)
        if not isinstance(node, dict):
            raise ValueError("ChatGPT 节点格式错误")
        chain.append(node)
        if "parent" not in node:
            raise ValueError("ChatGPT 节点缺少 parent")
        parent = node["parent"]
        if parent is None:
            break
        if not isinstance(parent, str) or parent not in mapping:
            raise ValueError("ChatGPT 节点断链")
        node_id = parent
    chain.reverse()
    lines = []
    for node in chain:
        msg = node.get("message")
        if msg is None:
            continue
        if not isinstance(msg, dict):
            raise ValueError("ChatGPT 消息格式错误")
        author = msg.get("author")
        if not isinstance(author, dict):
            continue
        role = author.get("role", "")
        if not isinstance(role, str):
            role = str(role)
        content = msg.get("content")
        if not isinstance(content, dict):
            continue
        parts = content.get("parts")
        if not isinstance(parts, list):
            continue
        texts = [p for p in parts if isinstance(p, str)]
        if texts:
            lines.append(str(role) + ": " + "\n".join(texts))
    return {"source": "chatgpt", "id": cid, "title": title, "text": "\n".join(lines)}
