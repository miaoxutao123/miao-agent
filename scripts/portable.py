"""Build an isolated, offline Windows runtime from the official embed archive and pinned wheels."""
from pathlib import Path, PurePosixPath
import base64
import json
import tarfile
import hashlib
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EMBED = "python-3.14.6-embed-amd64.zip"
DIGEST = "df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c"
NODE = "node-v24.18.0-win-x64"
NODE_DIGEST = "0ae68406b42d7725661da979b1403ec9926da205c6770827f33aac9d8f26e821"


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("checksum mismatch: " + path.name)


def add_language_services(cache, archive):
    """Package only pinned archives. Do not copy the developer's node_modules."""
    node = cache / (NODE + ".zip")
    verify(node, NODE_DIGEST)
    prefix = "miao-agent/lsp/"
    with zipfile.ZipFile(node) as z:
        for name in ("node.exe", "LICENSE"):
            archive.writestr(prefix + name, z.read(NODE + "/" + name))
    packages = json.loads((ROOT / "lsp/package-lock.json").read_text("utf-8"))["packages"]
    for name in ("pyright", "typescript", "typescript-language-server"):
        key = "node_modules/" + name
        lock = packages[key]
        source = cache / (name + "-" + lock["version"] + ".tgz")
        digest = base64.b64encode(hashlib.sha512(source.read_bytes()).digest()).decode()
        if "sha512-" + digest != lock["integrity"]:
            raise ValueError("checksum mismatch: " + source.name)
        with tarfile.open(source) as tgz:
            for entry in tgz:
                path = PurePosixPath(entry.name).relative_to("package")
                if not entry.isfile() or ".." in path.parts:
                    raise ValueError(entry.name)
                archive.writestr(prefix + key + "/" + path.as_posix(), tgz.extractfile(entry).read())


def prepare(cache, output):
    if output.exists():
        raise ValueError("use a new directory for the Python runtime")
    embed = cache / EMBED
    verify(embed, DIGEST)
    with zipfile.ZipFile(embed) as z:
        for member in z.infolist():
            if member.filename.lower() not in {"vcruntime140.dll","vcruntime140_1.dll"}:
                z.extract(member, output)
    # No user site, PYTHONPATH or working directory on sys.path.
    (output / "python314._pth").write_text(
        "python314.zip\n.\nLib/site-packages\n../agentflow\n../scripts\nimport site\n", encoding="ascii")
    libraries = output / "Lib/site-packages"
    for line in (ROOT / "agentflow/windows-py314.lock").read_text(encoding="ascii").splitlines():
        pin, digest = line.split(" --hash=sha256:")
        name, version = pin.split("==")
        filename = name.replace("-", "_") + "-" + version + "-"
        (wheel,) = (cache / "wheels314").glob(filename + "*.whl")
        verify(wheel, digest)
        with zipfile.ZipFile(wheel) as z:
            for entry in z.namelist():
                # The only .data entries in these wheels are two optional pywin32 installer scripts.
                if ".data/" not in entry:
                    z.extract(entry, libraries)
    print("Prepared", output)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
