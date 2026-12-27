"""Assemble deliverables from an explicit source allowlist. Never bundle state or secrets."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile
import tempfile

from portable import add_language_services, prepare

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / "desktop/tauri.conf.json").read_text(encoding="utf-8"))["version"]
GROUPS = ("windows/*.cs", "windows/*.manifest", "windows/*.ps1", "docs/images/*.png", "third_party/*.zip", "third_party/*.txt", "third_party/*.json", "examples/energy/*.py", "examples/energy/README.md", "library/*.py", "library/README.md", ".github/workflows/*.yml", "docs/*.md", "protocols/*.json", "scripts/*.py",
          "scripts/snapshots/*.zip", "scripts/snapshots/*.txt",
          "ports/native/*/*.rs", "ports/native/*/*.go", "ports/native/*/*.blood", "ports/native/*.txt",
          "agentflow/miao/*.py", "agentflow/tests/*.py", "gateway/cmd/**/*.go",
          "gateway/internal/**/*.go", "tools/src/**/*.rs", "desktop/src/*.rs",
          "desktop/src/*.tsx", "desktop/src/*.ts", "desktop/src/*.css", "desktop/*.mjs")
MANIFEST = ("LICENSE", "HANDBOOK.md", "RELEASE.md", "START_HERE.txt", ".gitattributes", ".gitignore", "README.md", "AGENTS.md", "agentflow/requirements.txt",
            "lsp/package.json", "lsp/package-lock.json",
            "agentflow/windows-py314.lock", "Miao.cmd", "Miao-API.cmd", "Miao-Install.cmd", "Miao-Google.cmd", "Miao-Voice.cmd", "Miao-Local-KB.cmd", "Miao-Pie.cmd", "Miao-TUI.cmd", "Miao-Both.cmd", "Miao-Search.cmd", "Miao-Search-Key.cmd",
            "desktop/src/microphone.js", "desktop/Cargo.toml", "desktop/Cargo.lock", "desktop/build.rs", "desktop/build.py", "desktop/resource_check.py",
            "desktop/.gitignore", "desktop/package.json", "desktop/package-lock.json",
            "desktop/tauri.conf.json", "desktop/tsconfig.json", "desktop/index.html",
            "agentflow/mcp.research.json", "agentflow/mcp.anysearch.json", "agentflow/mcp.anysearch-public.json",
            "agentflow/mcp.example.json", "agentflow/ssh.example.json", "agentflow/examples/catalog.py",
            "agentflow/mcp.blender.json", "agentflow/examples/blender_mcp.py", "agentflow/examples/inspect_blend.py",
            "agentflow/jobs.example.json", "agentflow/skills/blender-audit/SKILL.md",
            "agentflow/skills/blender-audit/scripts/check.py", "docs/clients.html",
            "gateway/internal/service/speech.ps1", "gateway/config.image.example.json", "gateway/go.mod", "gateway/go.sum", "gateway/config.google.example.json", "gateway/config.gemini.example.json", "gateway/config.multimodal.example.json", "gateway/config.text-retrieval.example.json", "gateway/config.example.json", "gateway/config.strata.json",
            "gateway/config.routing.example.json", "gateway/config.hybrid.example.json", "gateway/config.cloud.json",
            "tools/Cargo.toml", "tools/Cargo.lock")


def sources():
    files = {ROOT / path for path in MANIFEST}
    for pattern in GROUPS:
        files.update(ROOT.glob(pattern))
    for file in files:
        assert file.resolve().is_relative_to(ROOT) and file.is_file() and not file.is_symlink()
        if file.suffix == ".png":
            assert file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), file
            continue
        if file.suffix == ".zip":
            with zipfile.ZipFile(file) as snapshot:
                assert snapshot.testzip() is None, file
            continue
        text = file.read_text(encoding="utf-8")
        assert "\ufffd" not in text and str(ROOT) not in text and (".codex/" + "visualizations/") not in text, file
        if file.suffix == ".md":
            assert text.count(chr(96) * 3) % 2 == 0
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if "://" not in link:
                    assert (file.parent/link.split("#")[0]).resolve() in files, (file, link)
    return sorted(files)


def build(runtime=None, cache=None):
    paths = sources()
    label = "windows-x64" if runtime else "source"
    if runtime:
        # Keep historical benchmark archives in source distributions only.
        paths = [p for p in paths if p.parent != ROOT/"scripts/snapshots" or p.suffix != ".zip"]
        paths.extend(ROOT / "bin" / name for name in (
            "miao-gateway.exe", "miao-tools.exe", "miao-app.exe", "WebView2Loader.dll"))
    target = ROOT / "dist" / f"miao-agent-{VERSION}-{label}.zip"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(path, "miao-agent/" + path.relative_to(ROOT).as_posix())
        if runtime:
            archive.write(ROOT / "bin/Miao.exe", "miao-agent/Miao.exe")
            add_language_services(cache, archive)
            for file in sorted(runtime.rglob("*")):
                if file.is_file():
                    archive.write(file, "miao-agent/runtime/" + file.relative_to(runtime).as_posix())
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
    print(target.name, len(archive.namelist()), "files", target.stat().st_size, "bytes")
    return hashlib.sha256(target.read_bytes()).hexdigest() + "  " + target.name


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-cache", type=Path)
    args = parser.parse_args()
    checksums = [build()]
    if args.runtime_cache:
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            prepare(args.runtime_cache, runtime)
            checksums.append(build(runtime, args.runtime_cache))
    (ROOT / f"dist/SHA256SUMS-{VERSION}.txt").write_text("\n".join(checksums)+"\n", encoding="ascii")
