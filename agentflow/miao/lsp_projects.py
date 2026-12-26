"""Build language-specific settings from allowlisted declarations, never executable project config."""
import json
from pathlib import PurePosixPath
import re
import tomllib


def _config(manifests, name):
    try:
        raw = manifests.get(name, "")
        if name == "pyproject.toml":
            data = tomllib.loads(raw).get("tool", {}).get("pyright", {})
        else:
            data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, AttributeError, RecursionError):
        return {}


def _relative(value):
    if not isinstance(value, str) or not value or re.search(r"[:\\$%\x00-\x1f]", value):
        return None
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or value.startswith("~"):
        return None
    return str(path)


def _python(docs, manifests):
    data = _config(manifests, "pyrightconfig.json") or _config(manifests, "pyproject.toml")
    folders = {str(p) for key in docs for p in PurePosixPath(key).parents}
    roots = sorted(p for p in folders if p == "src" or p.endswith("/src"))

    def extras(config):
        paths = config.get("extraPaths")
        if isinstance(paths, list):
            return [p for value in paths if (p := _relative(value)) in folders]
        return []

    paths = list(dict.fromkeys(extras(data) + roots))
    options = {"typeCheckingMode": "basic", "extraPaths": paths}
    if (stubs := _relative(data.get("stubPath"))) in folders:
        options["stubPath"] = stubs
    environments = data.get("executionEnvironments")
    if isinstance(environments, list):
        options["executionEnvironments"] = [
            {"root": root, "extraPaths": extras(env) + paths}
            for env in environments if isinstance(env, dict) and (root := _relative(env.get("root"))) in folders]
    return {"pyrightconfig.json": json.dumps(options)}


def _typescript(manifests):
    options = {"allowJs": True, "checkJs": True, "noEmit": True, "strict": True,
               "target": "ES2022", "moduleResolution": "Node", "jsx": "preserve", "types": []}
    raw = _config(manifests, "tsconfig.json") or _config(manifests, "jsconfig.json")
    if raw.get("extends") in ("./tsconfig.base.json", "./tsconfig.base"):
        base = _config(manifests, "tsconfig.base.json")
    else:
        base = {}
    supplied = {}
    for cfg in (base, raw):
        if isinstance(cfg.get("compilerOptions"), dict):
            supplied.update(cfg["compilerOptions"])
    if root := _relative(supplied.get("baseUrl", ".")):
        options["baseUrl"] = root
        mappings = supplied.get("paths")
        if isinstance(mappings, dict):
            paths = {}
            for name, values in mappings.items():
                if not _relative(name) or name.count("*") > 1 or not isinstance(values, list):
                    continue
                targets = [p for val in values if (p := _relative(val)) and p.count("*") <= name.count("*")]
                if targets:
                    paths[name] = targets
            options["paths"] = paths
    return {"tsconfig.json": json.dumps({"compilerOptions": options})}


def project_files(group, docs, manifests):
    if group == "py":
        return _python(docs, manifests)
    if group == "js":
        return _typescript(manifests)
    if group == "go":
        match = re.search(r"(?m)^module[ \t]+([A-Za-z0-9_.\-/]+)[ \t]*$", manifests.get("go.mod", ""))
        module = match[1] if match else "miao.local/workspace"
        return {"go.mod": f"module {module}\n\ngo 1.22\n"}
    roots = [p for p in docs if PurePosixPath(p).name in ("lib.rs", "main.rs")]
    crates = [{"root_module": p, "edition": "2021", "deps": [], "cfg": [],
               "is_workspace_member": True} for p in (roots or list(docs))]
    return {"rust-project.json": json.dumps({"crates": crates})}
