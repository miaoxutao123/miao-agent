"""Check that published examples match the Python tools and the default Go configuration."""
import json
import sys
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"agentflow"))
from miao.clients import ALL_TOOLS, CODE_TOOLS, INFERENCE_TIMEOUT, known_call  # noqa: E402


def load(name):
    return json.loads((root/name).read_text(encoding="utf-8"))


def check():
    version = load("desktop/tauri.conf.json")["version"]
    for name in ("desktop/package.json", "desktop/package-lock.json"):
        assert load(name)["version"] == version
    assert load("desktop/package-lock.json")["packages"][""]["version"] == version
    for name in ("desktop", "tools"):
        assert tomllib.loads((root / name / "Cargo.toml").read_text("utf8"))["package"]["version"] == version
    for name in ("START_HERE.txt", "RELEASE.md", "desktop/src/welcome.tsx"):
        assert version in (root / name).read_text("utf8"), name
    assert load("protocols/tools.v1.json") == ALL_TOOLS
    assert load("protocols/coding.v1.json") == CODE_TOOLS
    config = load("gateway/config.example.json")
    strata = load("gateway/config.strata.json")
    assert strata["projects"][strata["clients"]["agent"]["project"]] == ["qwen4"]
    assert strata["roles"]["code"] == ["qwen4"] and strata["models"]["qwen4"]["temperature"] == 0
    assert strata["roles"]["review"] == ["qwen4"]
    example = load("protocols/multimodal.v1.json")
    assert strata["models"]["qwen4"]["input_modalities"] == ["text", "image"]
    assert example["inference"]["messages"][0]["content"][1]["type"] == "image_url"
    for profile, alias, size in (("text-retrieval", "embed-local", 512),
                                 ("multimodal", "embed-local", 768), ("gemini", "embed-gemini", 3072)):
        cfg = load(f"gateway/config.{profile}.example.json")
        spec = cfg["models"][alias]
        assert spec["dimensions"] == size and spec["model_version"] and spec["embedding_space"]
        assert set(cfg["projects"]["strata"]) == set(cfg["models"])
        assert cfg["models"]["qwen4"] == strata["models"]["qwen4"]
        if profile == "gemini":
            assert spec["protocol"] == "gemini_embeddings" and spec["key_env"] == "MIAO_PIEXIAN_KEY"
            assert example["cloud_headers"] == {"X-Miao-Allow-Cloud":"1"}
            assert example["cloud_embedding"]["role_or_model"] == "model:" + alias
            assert all(alias not in values for values in cfg["roles"].values())
        else:
            assert example["local_embedding"]["role_or_model"] == "model:" + alias
            assert cfg["models"][example["rerank"]["role_or_model"][6:]]["protocol"] == "rerank"
    google=load("gateway/config.google.example.json")
    direct=google["models"]["embed-google"]
    assert google["gemini_speech"] and direct["key_env"]=="MIAO_GEMINI_KEY"
    assert direct["embedding_space"]=="gemini-embedding-2" and direct["dimensions"]==3072
    assert direct["model_version"]!=load("gateway/config.gemini.example.json")["models"]["embed-gemini"]["model_version"]
    assert not any("embed-google" in roles for roles in google["roles"].values())
    image = load("gateway/config.image.example.json")
    from miao.clients import CLOUD_IMAGE_MODELS
    assert set(image["projects"]["strata"]) == {"qwen4",*CLOUD_IMAGE_MODELS}
    assert image["models"]["qwen4"] == strata["models"]["qwen4"]
    for name in CLOUD_IMAGE_MODELS:
        target = image["models"][name]
        assert target["protocol"]=="pie_images" and target["key_env"]=="MIAO_PIEXIAN_KEY"
        assert all(name not in role for role in image["roles"].values())
    cloud = load("gateway/config.cloud.json")
    assert INFERENCE_TIMEOUT.read > max(cloud["deadline_seconds"], strata["deadline_seconds"])
    assert cloud["openai_proxy"] == "http://127.0.0.1:10808"
    assert cloud["roles"]["resilient"] == ["gpt-6.1-terra", "qwen4"]
    assert all(cloud["roles"][name] == ["qwen4"] for name in ("main", "code", "fast", "review"))
    assert cloud["project_budget_micros"] == {"cloud": 1_000_000}
    assert set(cloud["projects"]["cloud"]) == set(cloud["models"])
    for name in ("gpt-6.2-sol", "gpt-6.1-terra"):
        entry = cloud["models"][name]
        assert entry["key_env"] == "MIAO_OPENAI_KEY" and entry["protocol"] == "openai_responses"
        assert entry["tools"] and entry["token_counter"] == "byte_estimate"
    kimi = cloud["models"]["k3.2-flash"]
    assert kimi["subscription"] and not kimi["tools"] and kimi["key_env"] == "MIAO_KIMI_KEY"
    hybrid = load("gateway/config.hybrid.example.json")
    assert hybrid["project_budget_micros"]["hybrid"] == 1_000_000
    assert all(route == ["qwen4"] for route in hybrid["roles"].values())
    for alias in ("mini54", "mini5"):
        model = hybrid["models"][alias]
        assert model["key_env"] == "MIAO_OPENAI_KEY" and model["max_completion_tokens"]
        assert model["token_counter"] == "byte_estimate" and "temperature" not in model
    case = load("protocols/roundtrip.v1.json")
    req = case["inference"]
    client = config["clients"]["agent"]
    assert req["project_id"] == client["project"]
    allowed = config["projects"][client["project"]]
    assert config["roles"][req["role_or_model"].split(":")[1]][0] in allowed
    call = case["completed"]["data"]["tool_calls"][0]
    assert known_call(call)
    assert case["prepare"]["params"]["arguments"] == call["arguments"]
    assert case["prepare"]["params"]["name"] == call["name"]
    assert case["completed"]["request_id"] == req["request_id"]
    print("Protocol examples, retrieval, Strata and cloud profiles, and Python definitions verified.")


if __name__ == "__main__":
    check()
