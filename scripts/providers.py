"""Explicit cloud profile. Never source shell commands or read a target repository's dotenv."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLOUD = ROOT / "gateway/config.cloud.json"
KEYS = ("MIAO_OPENAI_KEY", "MIAO_KIMI_KEY")


def credentials(path):
    result = {k: os.getenv(k, "").strip() for k in KEYS}
    if not all(result.values()) and path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            name, value = name.strip(), value.strip()
            if name in result and not result[name]:
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1].strip()
                result[name] = value
    return result


def google_settings(path=ROOT/".env"):
    key="MIAO_GEMINI_KEY"
    value=os.environ.get(key,"").strip()
    if not value and path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            k,_,v=line.partition("=")
            if k.strip()==key:
                value=v.strip().strip("'\"").strip()
                break
    if not value:
        raise SystemExit("Set MIAO_GEMINI_KEY in the environment or the application .env")
    return {key:value, "MIAO_GOOGLE_EMBED_MODEL":"gemini-embedding-2",
            "MIAO_GOOGLE_EMBED_URL":"https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:batchEmbedContents"}


def cloud_settings(strata, path=ROOT / ".env", *, kimi_only=False):
    pair = credentials(path)
    key = pair["MIAO_KIMI_KEY"]
    if not key or key in (strata.strip(), pair["MIAO_OPENAI_KEY"]):
        raise SystemExit("Set an independent MIAO_KIMI_KEY in the environment or application .env")
    server = {"cn":"api.kimi.com","global":"api.kimi.ai"}.get(os.getenv("MIAO_KIMI_REGION","cn"))
    if not server:
        raise SystemExit("MIAO_KIMI_REGION must be cn or global")
    kimi = {"MIAO_KIMI_KEY": key, "MIAO_KIMI_URL": f"https://{server}/coding/v1/chat/completions",
            "MIAO_KIMI_FLASH": "k3.2-flash"}
    if kimi_only:
        return kimi
    if not pair["MIAO_OPENAI_KEY"] or pair["MIAO_OPENAI_KEY"] == strata.strip():
        raise SystemExit("Set an independent MIAO_OPENAI_KEY in the environment or application .env")
    return kimi | {"MIAO_OPENAI_KEY": pair["MIAO_OPENAI_KEY"], "MIAO_RESPONSES_URL": "https://api.openai.com/v1/responses",
                   "MIAO_SOL": "gpt-6.2-sol", "MIAO_TERRA": "gpt-6.1-terra"}
