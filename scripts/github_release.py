"""Verify a published release, or explicitly promote a prepared GitHub draft. Requires gh."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import release_check
from release_check import require


def api(path, *args, output=None):
    repo = os.environ["GITHUB_REPOSITORY"]
    command = ["gh", "api", f"repos/{repo}/{path}", *args]
    if output is not None:
        with output.open("xb") as stream:
            subprocess.run(command, stdout=stream, check=True)
    else:
        return json.loads(subprocess.check_output(command))


def tagged_commit(tag):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"], text=True
    ).strip()


def green_main(tag):
    sha = tagged_commit(tag)
    require(sha == os.environ["GITHUB_SHA"], "tag must point to the selected main commit")
    runs = api("actions/workflows/check.yml/runs?branch=main&event=push&per_page=1&head_sha=" + sha)["workflow_runs"]
    require(runs and runs[0]["head_sha"] == sha and runs[0]["conclusion"] == "success",
            "main push has no successful CI for the tag commit")
    require(api("commits/" + tag)["sha"] == sha, "remote tag changed")
    require(api("git/ref/heads/main")["object"]["sha"] == sha, "remote main changed")


def draft(tag):
    pages = api("releases?per_page=100", "--paginate", "--slurp")
    matches = [r for page in pages for r in page if r["tag_name"] == tag and r["draft"]]
    require(len(matches) == 1, "expected one prepared draft for this tag")
    return matches[0]


def retrieve(release, folder, expected):
    rows = release["assets"]
    require(len(rows) == len(expected) and {r["name"] for r in rows} == expected, "incorrect asset set")
    for row in rows:
        require(row["state"] == "uploaded", "incomplete release attachment")
        dest = folder / row["name"]
        api(f"releases/assets/{int(row['id'])}", "-H", "Accept: application/octet-stream", output=dest)
        with dest.open("rb") as stream:
            require("sha256:" + file_digest(stream, "sha256").hexdigest() == row["digest"],
                    "GitHub digest mismatch: " + dest.name)


def fingerprint(release):
    return (release["id"], release["tag_name"], release["name"], release["body"], release["prerelease"],
            sorted((a["id"], a["name"], a["digest"], a["state"]) for a in release["assets"]))


def run(tag, publish=False):
    expected = release_check.asset_names(tag)
    if publish:
        require(os.environ.get("GITHUB_REF") == "refs/heads/main"
                and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch",
                "publication requires a manual dispatch on main")
        green_main(tag)
        release = draft(tag)
    else:
        release = api("releases/tags/" + tag)
    require(release["tag_name"] == tag and release["draft"] == publish and not release["prerelease"],
            "unexpected release state")
    with TemporaryDirectory() as tmp:
        retrieve(release, Path(tmp), set(expected))
        release_check.check(tag, Path(tmp))
    if publish:
        green_main(tag)
        path = f"releases/{int(release['id'])}"
        current = api(path)
        require(current["draft"] and fingerprint(current) == fingerprint(release),
                "draft or attachments changed during verification")
        result = api(path, "--method", "PATCH", "-F", "draft=false", "-F", "prerelease=false")
        require(not result["draft"] and fingerprint(result) == fingerprint(release),
                "published metadata or assets do not match the verified draft")
        print("Published", result["html_url"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    try:
        run(args.tag, args.publish)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Release check failed: {exc}\n")
