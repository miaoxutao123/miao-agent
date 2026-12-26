"""Local launcher credential for the optional AnySearch MCP. Never write a plaintext credential."""
from getpass import getpass
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / ".runtime" / "anysearch.dpapi"
NAME = "ANYSEARCH_API_KEY"
ENDPOINT = "https://api.anysearch.com/mcp"


def protected(data, *, save):
    sys.path.insert(0, str(ROOT / "agentflow"))
    try:
        from miao.secret_store import protected as transform
    finally:
        sys.path.pop(0)
    return transform(data, save=save)


def configured(work):
    key = os.getenv(NAME, "").strip()
    if key:
        return key
    if os.name == "nt" and SAVED.is_file():
        if SAVED.resolve().is_relative_to(work.resolve()):
            raise ValueError("keep application credentials outside the selected workspace")
        return protected(SAVED.read_bytes(), save=False).decode("utf-8")
    env = ROOT / ".env"
    if env.is_file() and not env.resolve().is_relative_to(work.resolve()):
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == NAME:
                return v.strip().strip("'\"")
    return ""


def for_mcp(path, work):
    if not path:
        return {}
    conf = json.loads(path.read_text(encoding="utf-8-sig"))
    entries = conf.get("mcpServers", conf.get("servers", {}))
    if not any(item.get("url") == ENDPOINT and item.get("headers", {}).get("Authorization") ==
               "Bearer ${ANYSEARCH_API_KEY}" for item in entries.values()):
        return {}
    key = configured(work)
    if not key:
        raise SystemExit("Set ANYSEARCH_API_KEY, run scripts/anysearch_key.py or select mcp.anysearch-public.json")
    return {NAME:key}


def main():
    if os.name != "nt" or not sys.stdin.isatty():
        raise SystemExit("Use a Windows terminal or set ANYSEARCH_API_KEY")
    key = getpass("AnySearch key (hidden): ").strip()
    if not key.startswith("as_sk_") or any(c.isspace() for c in key):
        raise SystemExit("Invalid AnySearch key shape")
    SAVED.parent.mkdir(parents=True, exist_ok=True)
    saved = protected(key.encode("utf-8"), save=True)
    if protected(saved, save=False) != key.encode("utf-8"):
        raise SystemExit("Credential verification failed")
    SAVED.write_bytes(saved)
    print("Saved encrypted credential for the current Windows user.")


if __name__ == "__main__":
    main()
