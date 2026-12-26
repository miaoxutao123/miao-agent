"""Owner-confirmed, one-shot validation of a pinned upstream and its consumer."""
import asyncio
import json
import os
from pathlib import Path
import re
import tempfile
import time

from . import test_profiles
from .clients import Runner
from .isolation import MAX_FILE, MAX_TOTAL, content, exclude, git, inspect_worktree, sha
from .quality import passed
from .store import Conflict, fingerprint, uid
from .workspace_hub import branch_status


def snapshot(root, head, dest):
    """Extract regular committed blobs without checkout filters, local changes or build products."""
    tree = git(root, "ls-tree", "-r", "-l", "-z", head)
    files, total, skipped = [], 0, 0
    for line in tree.split(b"\0"):
        if not line:
            continue
        fields, path = line.split(b"\t", 1)
        mode, _, oid, length = fields.split()
        name = os.fsdecode(path)
        if mode not in (b"100644", b"100755") or int(length) > MAX_FILE or exclude(root, name):
            skipped += 1
            continue
        total += int(length)
        if total > MAX_TOTAL or len(files) >= 10000:
            raise Conflict("联合验证超出单个项目的快照限制")
        files.append((name, mode, oid, int(length)))
    if not files:
        raise Conflict("项目没有可验证的文件")
    dest.mkdir()
    blobs = git(root, "cat-file", "--batch", data=b"".join(f[2] + b"\n" for f in files))
    offset, hashes = 0, {}
    for name, mode, oid, size in files:
        start = blobs.index(b"\n", offset) + 1
        if blobs[offset:start].split() != [oid, b"blob", str(size).encode()]:
            raise Conflict("提交对象与文件清单不符")
        data = blobs[start:start+size]
        offset = start + size + 1
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        if os.name != "nt" and mode == b"100755":
            path.chmod(0o755)
        hashes[name] = sha(data)
    return hashes, skipped


def stage_files(root, head, work, upstream):
    files, skipped = snapshot(root, head, work)
    result = {"files": len(files), "skipped": skipped, "source": fingerprint(files)}
    if upstream:
        other, revision, expected = upstream
        if (work / "upstream").exists():
            raise Conflict("下游项目的 upstream 路径已被占用")
        # Use a new copy of the exact source, never carry executable products across stages.
        shared, _ = snapshot(other, revision, work / "upstream")
        if fingerprint(shared) != expected:
            raise Conflict("上游文件与首阶段不一致")
        files.update({"upstream/" + key: digest for key, digest in shared.items()})
        result["dependency"] = expected
    return files, result


def unchanged(work, files):
    return all(not exclude(work, name) and sha(content(work, name)) == digest
               for name, digest in files.items())


def profile_action(profile, consumer):
    action = test_profiles.action(profile)
    if consumer and profile in ("python_unittest", "pytest"):
        # Discovery must not count the mounted library's own suite as evidence for its consumer.
        action["binding"]["args"].append("-v" if profile == "python_unittest" else "--ignore=upstream")
    return action


def consumer_tests(log):
    with log.open(encoding="utf8", errors="replace") as stream:
        return any(re.match(r"^\w+ \((?!upstream\.)[\w.]+\)", line) for line in stream)


async def stage(binary, root, spec, upstream=None):
    start = time.monotonic()
    profile = spec["profile"]
    with tempfile.TemporaryDirectory(prefix="miao-joint-") as tmp:
        base = Path(tmp).resolve()
        work = base / "work"
        files, result = await inspect_worktree(stage_files, root, spec["head"], work, upstream)
        runner = Runner(binary, work, base / "jobs")
        await inspect_worktree(test_profiles.configure, runner)
        job = uid()
        command = profile_action(profile, upstream is not None)
        runner.config["test_profiles"][profile]["binding"]["args"] = command["binding"]["args"]
        try:
            response = await runner.execute(job, command, True)
            async with asyncio.timeout(command["binding"]["timeout_ms"] / 1000 + 15):
                while response.get("result", {}).get("state") == "running":
                    await asyncio.sleep(.1)
                    response = await runner.execute(uid(), {"name":"bg_status", "arguments":{"job_id":job}}, False)
        finally:
            await runner.close()
        item = response.get("result", {})
        ok = passed(item) and not test_profiles.no_tests(profile, item)
        if ok and upstream and profile == "python_unittest":
            ok = await inspect_worktree(consumer_tests, runner.jobs_dir / job / "stderr.log")
            if not ok:
                item["error"] = "no_downstream_tests"
        clean = await inspect_worktree(unchanged, work, files)
        result.update(profile=profile, head=spec["head"], passed=ok and clean, unchanged=clean,
                      exit_code=item.get("exit_code"), seconds=round(time.monotonic() - start, 3))
        if not result["passed"]:
            result["error"] = "source_changed" if not clean else item.get("error") or "check_failed"
        return result


def revisions(hub, pin, upstream, downstream):
    if not pin or not hub.catalog:
        raise Conflict("请先固定一个上游项目")
    try:
        source = hub.catalog.resolve(pin["id"])
        before, after = branch_status(source), branch_status(hub.root)
    except (OSError, ValueError) as exc:
        raise Conflict("找不到已固定的工作区") from exc
    if (source == hub.root or not before or before["dirty"] or before["head"] != pin["head"]
            or not after or after["dirty"] or after["head"] in ("", "(initial)")):
        raise Conflict("请检查两个工作区的未提交内容和固定提交")

    def spec(status, profile, consumer):
        return {"head": status["head"], "profile": profile, "binding": fingerprint(profile_action(profile, consumer))}

    plan = {"upstream": spec(before, upstream, False), "downstream": spec(after, downstream, True),
            "project": pin["id"], "mount": "upstream/"}
    return source, plan


class JointChecks:
    """A plan is consumed atomically. Interrupted work needs a fresh owner decision."""
    def __init__(self, hub, binary):
        self.hub, self.binary, self.db = hub, binary, hub.db
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS joint_checks(
                id TEXT PRIMARY KEY, state TEXT NOT NULL, plan TEXT NOT NULL, stages TEXT NOT NULL)""")
            self.db.execute("UPDATE joint_checks SET state='interrupted' WHERE state='running'")

    async def current(self, upstream, downstream):
        pin = self.hub.dependency()
        result = await inspect_worktree(revisions, self.hub, pin, upstream, downstream)
        if pin != self.hub.dependency():
            raise Conflict("验证期间上游已更换")
        return result

    async def check(self, plan):
        source, current = await self.current(plan["upstream"]["profile"], plan["downstream"]["profile"])
        if plan != current:
            raise Conflict("验证计划已过期，请重新生成")
        return source

    async def handle(self, data):
        action = data["action"]
        if action == "plan":
            _, plan = await self.current(data["upstream"], data["downstream"])
            key = uid()
            with self.db:
                self.db.execute("INSERT INTO joint_checks VALUES(?, 'planned', ?, '[]')", (key, json.dumps(plan)))
            return {"id": key, "state":"planned", "plan":plan}
        key = data["id"]
        row = self.db.execute("SELECT * FROM joint_checks WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("unknown plan")
        plan, stages = json.loads(row["plan"]), json.loads(row["stages"])
        if action == "verify":
            try:
                await self.check(plan)
                current = True
            except Conflict:
                current = False
            return dict(id=key, plan=plan, stages=stages, state=row["state"], current=current,
                        valid=current and row["state"]=="passed")
        if action != "run" or data.get("confirm") is not True:
            raise ValueError("owner confirmation required")
        with self.db:
            if self.db.execute("SELECT 1 FROM joint_checks WHERE state='running'").fetchone():
                raise Conflict("请等待当前联合验证结束")
            if not self.db.execute("UPDATE joint_checks SET state='running' WHERE id=? AND state='planned'", (key,)).rowcount:
                raise Conflict("此计划已用过，禁止重复执行")
        state = "interrupted"
        try:
            source = await self.check(plan)
            stages.append(await stage(self.binary, source, plan["upstream"]))
            await self.check(plan)
            if stages[0]["passed"]:
                dependency = (source, plan["upstream"]["head"], stages[0]["source"])
                stages.append(await stage(self.binary, self.hub.root, plan["downstream"], dependency))
                await self.check(plan)
            state = "passed" if stages[-1]["passed"] else "failed"
        except Conflict:
            state = "invalidated"
            raise
        except (OSError, ValueError, TimeoutError) as exc:
            raise Conflict("联合验证未完成，请核对临时目录和测试配置") from exc
        finally:
            with self.db:
                self.db.execute("UPDATE joint_checks SET state=?, stages=? WHERE id=?",
                                (state, json.dumps(stages), key))
        return dict(id=key, state=state, stages=stages, plan=plan, valid=state=="passed")
