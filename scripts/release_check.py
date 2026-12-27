"""Offline verification of release assets against an existing local Git tag (Python 3.11+)."""
import argparse
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
import subprocess
import tomllib
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
BINARIES = {"bin/miao-app.exe", "bin/miao-tools.exe", "bin/miao-gateway.exe", "bin/WebView2Loader.dll"}
RUNTIME = {"runtime/python.exe", "runtime/LICENSE.txt", "lsp/node.exe", "lsp/LICENSE",
           "lsp/node_modules/pyright/LICENSE.txt", "lsp/node_modules/typescript/LICENSE.txt",
           "lsp/node_modules/typescript/ThirdPartyNoticeText.txt", "lsp/node_modules/typescript-language-server/LICENSE"}
PRIVATE = {".git", ".ssh", ".aws", ".codex", ".runtime", ".miao", ".venv", "__pycache__", "history",
           "sessions", "state", "secrets", "logs", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tag_files(tag):
    """Read raw blobs in one batch. Never check out a tag or execute any code from it."""
    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], input=data, cwd=ROOT)

    entries = git("ls-tree", "-rz", "--full-tree", "refs/tags/" + tag).split(b"\0")[:-1]
    objects = {}
    for entry in entries:
        meta, path = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        require(kind == b"blob" and mode in (b"100644", b"100755"), "non-file in tagged tree")
        objects[path.decode()] = oid
    contents = BytesIO(git("cat-file", "--batch", data=b"\n".join(objects.values()) + b"\n"))
    for path, oid in objects.items():
        actual, kind, size = contents.readline().split()
        require(actual == oid and kind == b"blob", "Git object mismatch")
        yield path, contents.read(int(size))
        require(contents.read(1) == b"\n", "truncated Git blob")


def members(archive, prefix):
    names = set()
    for entry in archive.infolist():
        path = entry.filename.removeprefix(prefix)
        parts = path.casefold().split("/")
        require(path != entry.filename and entry.filename == entry.orig_filename
                and not stat.S_ISLNK(entry.external_attr >> 16)
                and not any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in parts)
                and ":" not in path and "\\" not in path, "unexpected ZIP path or link")
        leaf = parts[-1]
        require(PRIVATE.isdisjoint(parts) and not any(p.startswith(".env") for p in parts)
                and not re.fullmatch(r"(?:credentials|secrets?|history|state|sessions?|tokens?)\.(?:jsonl?|ya?ml|txt|ini|toml)", leaf)
                and not leaf.endswith((".db", ".sqlite", ".sqlite3", ".log", ".pyc", ".pfx", ".p12", ".key", ".pdb"))
                and (not leaf.endswith(".pem") or path == "runtime/Lib/site-packages/certifi/cacert.pem"),
                "private file or state in ZIP")
        names.add(path)
    require(len({n.casefold() for n in names}) == len(archive.infolist()), "duplicate ZIP name")
    return names


def sums(body, digests, label):
    lines = sorted(body.decode("ascii").splitlines())
    require(lines == sorted(f"{h}  {name}" for name, h in digests.items()), f"{label} checksum list mismatch")


def verification(archive, version, packages):
    prefix = f"verification-{version}/"
    names = members(archive, prefix)
    checks = "SHA256SUMS.txt"
    require({checks, "packages.txt", "index.html"} <= names, "incomplete verification archive")
    sums(archive.read(prefix + checks),
         {p: sha256(archive.read(prefix + p)).hexdigest() for p in names - {checks}}, checks)
    sums(archive.read(prefix + "packages.txt"), packages, "packages.txt")
    reports = [n for n in names if n.endswith("-install-final.json")]
    require(len(reports) == 1, "missing or ambiguous installation report")
    report = json.loads(archive.read(prefix + reports[0]))
    require(report["portable"] == version and all(report[k] is True for k in
            ("busy_rejected", "bad_packages_rejected", "history_isolated", "launcher")), "installer evidence mismatch")


def versions(read, version):
    for name in ("desktop/package.json", "desktop/package-lock.json", "desktop/tauri.conf.json"):
        require(json.loads(read(name))["version"] == version, f"version mismatch in {name}")
    for folder in ("desktop", "tools"):
        package = tomllib.loads(read(folder + "/Cargo.toml").decode())["package"]
        locked = tomllib.loads(read(folder + "/Cargo.lock").decode())["package"]
        require(package["version"] == version and any(p["name"] == package["name"] and p["version"] == version
                for p in locked), f"Cargo version mismatch in {folder}")


def binary(name, body, version):
    offset = int.from_bytes(body[60:64], "little")
    require(body[:2] == b"MZ" and body[offset:offset+6] == b"PE\0\0d\x86", f"expected Windows x64 PE in {name}")
    if name == "bin/miao-app.exe":
        require((version + "\0").encode("utf-16le") in body, "desktop binary version mismatch")
    if name.startswith("bin/miao-"):
        flat = body.replace(b"\0", b"").lower().replace(b"\\", b"/")
        require(not re.search(rb"/+(?:users|home)/+[^/\r\n ]+|[a-z]:/+[\w ./-]{0,240}miao-agent/+", flat),
                f"personal build path in {name}")


def packages(source, portable, version, tag):
    prefix = "miao-agent/"
    src, win = members(source, prefix), members(portable, prefix)
    read = lambda name: source.read(prefix + name)
    installed = lambda name: portable.read(prefix + name)
    tagged = set()
    for name, blob in tag_files(tag):
        tagged.add(name)
        require(name in src, f"missing tagged file {name}")
        data = read(name)
        if not name.endswith((".zip", ".png")):
            data, blob = data.replace(b"\r\n", b"\n"), blob.replace(b"\r\n", b"\n")
        require(data == blob, f"source differs from tag in {name}")
    require(src == tagged, "untagged files in source")
    shared = {p for p in src if not (p.startswith("scripts/snapshots/") and p.endswith(".zip"))}
    require(win & src == shared, "portable source list mismatch")
    for name in shared:
        require(read(name) == installed(name), f"portable source mismatch in {name}")
    versions(read, version)
    entries = BINARIES if version == "1.0.0" else BINARIES | {"Miao.exe"}
    require(entries | RUNTIME <= win, "missing portable binary or license")
    for name in win - shared:
        require(name in entries | RUNTIME or name.startswith(("runtime/", "lsp/node_modules/")),
                "unexpected portable file")
        require(not name.lower().endswith(("vcruntime140.dll", "vcruntime140_1.dll")), "unexpected VC runtime")
    for name in entries | {"lsp/node.exe", "runtime/python.exe"}:
        binary(name, installed(name), version)
    inventory = json.loads(read("third_party/inventory.json"))
    for name, key in (("MPL-2.0-SOURCES.zip", "mpl_archive"), ("THIRD_PARTY_NOTICES.txt", "notice"),
                      ("supplement.json", "supplement")):
        require(sha256(read("third_party/" + name)).hexdigest() == inventory[key + "_sha256"], "stale " + name)
    for row in inventory["components"]:
        if row["kind"] == "native":
            require(sha256(installed("bin/" + row["name"])).hexdigest() == row["sha256"], "loader mismatch")
        if row["kind"] == "wheel":
            for name, digest in row["notices"].items():
                text = installed("runtime/Lib/site-packages/" + name).decode("utf-8-sig")
                normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"
                require(sha256(normalized.encode()).hexdigest() == digest, "wheel notice mismatch")
    require(portable.testzip() is None, "corrupt portable archive")
    return len(src), len(win)


def asset_names(tag):
    require(re.fullmatch(r"v\d+\.\d+\.\d+", tag), "expected a vMAJOR.MINOR.PATCH release tag")
    version = tag[1:]
    src, win = (f"miao-agent-{version}-{label}.zip" for label in ("source", "windows-x64"))
    evidence = f"verification-{version}.zip"
    manifest = f"release-SHA256-{version}.txt"
    files = (src, win, evidence, manifest)
    if version == "1.0.0":
        return files
    return (*files, f"MiaoAgent-{version}-Setup-x64.exe")


def check_installer(installer, portable, version):
    # The Windows builder embeds the original ZIP as a managed resource.
    # Inspect the bytes on any runner without starting the executable.
    body = installer.read_bytes()
    binary(installer.name, body, version)
    require(portable.read_bytes() in body, "installer does not contain the verified portable ZIP")


def check(tag, assets):
    expected = asset_names(tag)
    src, win, evidence, manifest, *installers = expected
    version = tag[1:]
    items = list(assets.iterdir())
    require({p.name for p in items} == set(expected)
            and all(p.is_file() and not p.is_symlink() for p in items), f"expected exactly {len(expected)} release files")
    digests = {}
    for name in (src, win, evidence, *installers):
        with (assets / name).open("rb") as f:
            digests[name] = file_digest(f, "sha256").hexdigest()
    sums((assets / manifest).read_bytes(), digests, manifest)
    for installer in installers:
        check_installer(assets / installer, assets / win, version)
    with ZipFile(assets / evidence) as archive:
        verification(archive, version, {p: digests[p] for p in (src, win)})
    with ZipFile(assets / src) as source, ZipFile(assets / win) as portable:
        total, count = packages(source, portable, version, tag)
    print(f"PASS {tag}: {len(expected)} assets, {total} tagged source files, {count} Windows files, verification checksums")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args()
    try:
        check(args.tag, args.assets)
    except (ValueError, OSError, KeyError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"FAIL {error}\n")
