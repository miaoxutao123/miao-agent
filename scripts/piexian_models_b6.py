"""Read-only discovery. Never infer billed generation support from a model name."""
import argparse
from http.client import HTTPSConnection
import json
import os
import re


def catalog():
    token = os.environ["MIAO_PIEXIAN_KEY"]
    conn = HTTPSConnection("api.pie-xian.com", timeout=30)
    try:
        conn.request("GET", "/v1/models", headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"catalog unavailable, HTTP {response.status}")
        data = json.loads(response.read(4 << 20))["data"]
    finally:
        conn.close()
    # Return only public-style model identifiers relevant to discovery.
    ids = {row["id"] for row in data if isinstance(row, dict) and isinstance(row.get("id"), str)
           and re.fullmatch(r"[a-zA-Z0-9/_.:-]{1,128}", row["id"]) and "sk-" not in row["id"].lower()
           and token not in row["id"]}
    return {"embedding": "gemini-embedding-2" in ids,
            "image_candidates":sorted(m for m in ids if re.search(
                "image|dall-e|imagen|flux|seedream|stable-diffusion|recraft|banana|ideogram|kling.*img",m,re.I)),
            "rerank_candidates":sorted(m for m in ids if "rerank" in m.lower())}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true", required=True)
    p.parse_args()
    print(json.dumps(catalog(), ensure_ascii=True, indent=2))
