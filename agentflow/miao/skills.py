"""Index owner-selected skill packages. Only named instructions enter the conversation."""
import hashlib
import json
from pathlib import Path
import re


def discover(root):
    root = root.resolve(strict=True)
    if root.is_file():
        folders = json.loads(root.read_text(encoding="utf-8"))["skill_paths"]
        return discover_files([Path(p) / "SKILL.md" for p in folders])
    return discover_files(sorted(root.glob("*/SKILL.md")))


def discover_files(paths):
    import yaml

    skills, profiles = {}, {}
    for path in paths:
        text = path.read_text(encoding="utf-8-sig")
        if not text.startswith("---\n"):
            raise ValueError(f"missing skill front matter: {path}")
        header, end, body = text[4:].partition("\n---\n")
        meta = yaml.safe_load(header)
        name, description = meta["name"], meta["description"]
        if (not end or not body.strip() or name != path.parent.name or name in skills
                or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
                or not isinstance(description, str) or not description.strip()):
            raise ValueError(f"invalid skill: {path}")
        item = {"name": name, "description": description.strip(),
                "sha256": hashlib.sha256(text.encode()).hexdigest()}
        # Snapshot the fixed check at startup. Approval and Rust receive the same bytes.
        check = path.parent / "scripts" / "check.py"
        if check.is_file():
            profile = "skill_" + name.replace("-", "_")
            source = check.read_text(encoding="utf-8-sig")
            profiles[profile] = {"command": "{python}", "args": ["-I", "-S", "-X", "utf8", "-c", source],
                                 "timeout_ms": 15000}
            item["profile"] = profile
        skills[name] = (item, body.strip())
    return skills, profiles
