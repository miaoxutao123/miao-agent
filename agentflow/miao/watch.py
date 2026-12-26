"""An owner grants a parallel group a time-limited scope in its private worktrees."""
import asyncio
from contextlib import suppress
import json
import re
import time

from . import test_profiles
from .clients import GatewayFailure, encode
from .isolation import content, inspect_worktree, sha
from .store import Conflict, fingerprint, uid


class Watch:
    def __init__(self, groups):
        self.groups = groups
        self.dispatch = groups.dispatch
        self.store = groups.store
        self.db = self.store.db
        self.changed = self.dispatch.changed
        self.dispatch.engine.watch = self
        self.worker = None
        self.advancing = {}

    def start(self):
        self.worker = asyncio.create_task(self.run(), name="group-watch")

    async def close(self):
        if self.worker:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker
            self.worker = None
        jobs = list(self.advancing.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def active(self):
        return self.db.execute("SELECT * FROM parallel_watches WHERE state='active' ORDER BY rowid").fetchall()

    def timing(self, row, spec):
        # Member receipts survive restarts. Client polls and scheduler wakeups never reset the idle clock.
        now, start = int(time.time()), spec["started_at"]
        idle = spec.get("idle_minutes", 0)
        active = row["state"] == "active"
        last = spec.get("last_progress_at")
        if active and start <= now:
            progress = self.db.execute("""SELECT max(e.at) FROM events AS e
                WHERE e.kind IN ('state','model','isolated_change','test_result','review','autonomy') AND e.run_id IN
                (SELECT run_id FROM events WHERE kind='parallel' AND json_extract(body,'$.id')=?)""",
                (row["group_id"],)).fetchone()[0]
            last = max(start, progress or 0)
        deadline = (last or start) + idle * 60 if idle else None
        check = min(start if start > now else now + 5, row["expires_at"], deadline or row["expires_at"])
        end = now if active else spec.get("ended_at", last or start)
        return {"elapsed_seconds": max(0, end-start), "idle_seconds": max(0, end-(last or start)),
                "ended_at": spec.get("ended_at"), "last_progress_at": last, "idle_minutes": idle, "idle_until": deadline,
                "next_start_at": start if active and start > now else None,
                "next_check_at": check if active else None}

    def view(self, gid, detail=True):
        row = self.db.execute("SELECT * FROM parallel_watches WHERE group_id=? ORDER BY rowid DESC LIMIT 1",
                              (gid,)).fetchone()
        if not row:
            return {"state": "off"}
        result = {k: row[k] for k in ("id", "state", "reason", "expires_at", "max_approvals", "used")}
        spec = json.loads(row["spec"])
        result.update({k: spec[k] for k in ("started_at", "test_profile", "paths", "revision")})
        result["pinned"] = bool(spec["outputs"])
        result["autonomy"] = spec.get("autonomy")
        result.update(self.timing(row, spec))
        if detail:
            events = self.db.execute("""SELECT at,body FROM events WHERE kind='watch_approval'
                AND json_extract(body,'$.watch_id')=? ORDER BY seq DESC""", (row["id"],))
            result["history"] = [json.loads(e["body"]) | {"at": e["at"]} for e in events]
            receipts = self.db.execute("""SELECT e.seq,e.at,e.kind,e.run_id,json_extract(p.body,'$.task') task,
                CASE e.kind WHEN 'test_result' THEN json_extract(e.body,'$.exit_code')
                            WHEN 'review' THEN json_extract(e.body,'$.verdict') END result
                FROM events p JOIN events e ON p.run_id=e.run_id
                WHERE p.kind='parallel' AND json_extract(p.body,'$.id')=?
                AND e.kind IN ('isolated_change','test_result','review','autonomy','watch_approval','watch_revoked')
                AND e.seq>? AND e.seq<=? ORDER BY e.seq DESC LIMIT 32""",
                (gid, spec.get("from_seq", 0), spec.get("end_seq", 2**63-1)))
            result["receipts"] = [dict(e) for e in receipts]
        return result

    def group(self, group, detail=True):
        return group | {"watch": self.view(group["id"], detail)}

    def end(self, key, state, reason):
        row = self.db.execute("SELECT * FROM parallel_watches WHERE id=? AND state='active'", (key,)).fetchone()
        if not row:
            return
        spec = json.loads(row["spec"])
        spec["last_progress_at"] = self.timing(row, spec)["last_progress_at"]
        with self.db:
            self.store.withdraw_watch(key)
            spec["ended_at"] = int(time.time())
            spec["end_seq"] = self.db.execute("SELECT COALESCE(max(seq),0) FROM events").fetchone()[0]
            self.db.execute("UPDATE parallel_watches SET state=?,reason=?,spec=? WHERE id=?", (state, reason, encode(spec), key))
        self.changed.set()

    def command(self, gid, data, models=None):
        group = self.groups.view(gid, details=False)
        current = self.view(gid, False)
        if data["action"] == "stop":
            if current["state"] == "off" or current["id"] != data["id"]:
                raise Conflict("值守轮次已变，请刷新")
            self.end(data["id"], "stopped", "已停止代批，已派发的操作继续执行")
            return self.view(gid)
        if data["action"] != "start":
            raise ValueError()
        minutes, limit = data["minutes"], data["max_approvals"]
        delay = data.get("delay_seconds", 0)
        idle = data.get("idle_minutes", 0)
        now = int(time.time())
        start = data.get("start_at", now)
        paths, outputs = data["paths"], data.get("outputs", {})
        if (type(minutes) is not int or not 1 <= minutes <= 1440 or type(limit) is not int or not 1 <= limit <= 100
                or not isinstance(paths, list) or not 1 <= len(paths) <= 32 or len(set(paths)) != len(paths)
                or type(delay) is not int or not 0 <= delay <= 120
                or type(start) is not int or not now <= start <= now + 86400 or (delay and "start_at" in data)
                or type(idle) is not int or not 0 <= idle <= 1440
                or type(data["revision"]) is not int or not isinstance(outputs, dict)
                or outputs and (set(outputs) != set(paths) or not all(re.fullmatch("[0-9a-f]{64}", h) for h in outputs.values()))):
            raise ValueError()
        unstarted = group.get("deferred") and group["state"] == "paused" and not self.groups.members(gid)
        if (current["state"] == "active" or not (unstarted or group["state"] in ("running", "waiting"))
                or group["revision"] != data["revision"] or group["test_profile"] != data["test_profile"]):
            raise Conflict("任务组状态、版本或测试预设已变，请刷新")
        _, meta = self.groups.isolation._manifest(gid)
        if set(paths) - meta["files"].keys():
            raise Conflict("仅可授权共同基线中已有的确切文件")
        policy = self.groups.autonomy_policy(group, data.get("autonomy"))
        if policy:
            target = policy["takeover"]
            if (policy["planner"] not in models or
                    models[policy["planner"]].get("operation","generation")!="generation" or
                    target and not models.get(target, {}).get("tools")):
                raise Conflict("规划模型不可见或接管模型不支持工具")
        start += delay
        spec = {"started_at": start, "from_seq": self.db.execute("SELECT COALESCE(max(seq),0) FROM events").fetchone()[0],
                "idle_minutes": idle, "autonomy": policy,
                "paths": paths, "outputs": outputs, "test_profile": group["test_profile"],
                "revision": group["revision"], "binding": test_profiles.action(group["test_profile"])["binding"]}
        with self.db:
            self.db.execute("""INSERT INTO parallel_watches(id,group_id,spec,state,reason,expires_at,max_approvals)
                VALUES(?,?,?,'active',?,?,?)""", (uid(), gid, encode(spec), "监控隔离成员，等待范围内的操作",
                                                 start + minutes * 60, limit))
        self.changed.set()
        return self.view(gid)

    def check_graph(self, gid, spec, key):
        original = self.groups.original(gid)
        if any(e.get("revision", 0) > spec["revision"] and
               (not e.get("automatic") or "automation" in e and e["automation"]["watch_id"] != key)
               for field in ("amendments", "decompositions", "retries") for e in original.get(field, ())):
            raise Conflict("任务图或人工指令已修改，请重新授权")
        if test_profiles.action(spec["test_profile"])["binding"] != spec["binding"]:
            raise Conflict("测试命令或执行环境已改变")

    def verify(self, rid, allowed, spec, edits):
        self.groups.isolation.verify(rid, allowed)
        work = self.groups.isolation.workspace(rid)
        for edit in edits:
            path = edit["path"]
            data = content(work, path)
            if sha(data) != edit["expected_sha256"]:
                raise Conflict("编辑版本已改变")
            if spec["outputs"]:
                text = data.decode("utf-8")
                after = text.replace(edit["old"], edit["new"], 1)
                if text.count(edit["old"]) != 1 or sha(after.encode()) != spec["outputs"][path]:
                    raise Conflict("编辑结果与授权摘要不符")

    async def approve(self, row, spec, member):
        rid = member["run_id"]
        op = self.store.pending(rid)
        if op["expires"] <= time.time():
            raise Conflict("原审批已过期，需人工核对")
        call = json.loads(op["body"])
        args = call["arguments"]
        if op["fingerprint"] != fingerprint(self.store.scope, rid, op["id"], call):
            raise Conflict("审批内容已改变")
        edits, paths = [], []
        if call["name"] == "edit_files" and not call.get("binding"):
            edits = args["edits"]
            paths = [e["path"] for e in edits]
            if not paths or set(paths) - set(spec["paths"]):
                raise Conflict("编辑超出授权文件范围，请人工核对")
        elif call["name"] == "bg_start":
            profile = spec["test_profile"]
            targets = args.get("targets")
            action = test_profiles.targeted(profile, targets) if targets else test_profiles.action(profile)
            if not action or action["arguments"] != args or action["binding"] != call.get("binding"):
                raise Conflict("测试超出预设")
        else:
            raise Conflict("操作需要人工审批")
        await inspect_worktree(self.verify, rid, self.store.allowed_files(rid), spec, edits)
        if rid in self.dispatch.tasks or not self.current(row["id"]):
            return
        ticket = {"watch_id": row["id"], "group_id": row["group_id"], "run_id": rid,
                  "task": member["id"], "name": call["name"], "paths": paths}
        self.dispatch.schedule(rid, (op["id"], op["fingerprint"], True, ticket))
        self.changed.set()

    def current(self, key):
        # A previous group's Git check or this run's workspace open may have yielded.
        row = self.db.execute("SELECT * FROM parallel_watches WHERE id=? AND state='active'", (key,)).fetchone()
        if not row or self.dispatch.closing:
            return
        gid = row["group_id"]
        spec = json.loads(row["spec"])
        if row["expires_at"] <= time.time():
            self.end(key, "expired", "值守时限已到")
            return
        if spec["started_at"] > time.time():
            return
        self.check_graph(gid, spec, key)
        group = self.groups.view(gid, details=False)
        if group["state"] in ("ready_to_merge", "reviewed", "integrating", "published", "cancelled", "discarded"):
            self.end(key, "finished", "成员阶段已结束，整合与回写由用户确认")
            return
        # A dispatched operation stays ready until its receipt arrives.
        if any(t["state"] in ("paused", "unknown", "cancelled")
               or t["run_id"] and self.store.last(t["run_id"], "cancel_requested")
               for t in group["tasks"]):
            raise Conflict("成员已暂停、取消或结果未知，需要人工确认")
        if spec.get("idle_minutes") and self.timing(row, spec)["idle_until"] <= time.time():
            raise Conflict("值守期间未见新进度，已停止代批，请核对运行状态")
        if group["state"] == "blocked" and not spec.get("autonomy"):
            raise Conflict("存在未通过的成员，请核对失败原因")
        return row, spec, group

    def can_dispatch(self, key):
        try:
            return bool(self.current(key))
        except Conflict as exc:
            self.end(key, "attention", str(exc))
            return False

    async def advance(self, row):
        gid, key = row["group_id"], row["id"]
        current = self.current(key)
        if not current:
            return
        row, spec, group = current
        if group["state"] == "blocked":
            if row["used"] >= row["max_approvals"]:
                raise Conflict("本轮代批次数已用完")
            if not await self.groups.adapt(gid, spec["autonomy"], key, lambda: self.current(key)):
                raise Conflict("当前失败无法在授权范围内继续修复")
            self.changed.set()
            return
        # A cold daemon can have committed a final receipt just before its scheduler callback.
        if group["state"] == "paused":
            self.groups.recover(gid)
            self.groups.tick(gid, start=True)
        idle = [t for t in group["tasks"] if t["run_id"] and t["run_id"] not in self.dispatch.tasks]
        for member in idle:
            if member["state"] == "ready":
                rid = member["run_id"]
                await self.dispatch.prepare_resume(rid)
                if self.current(key):
                    self.dispatch.schedule(rid)
                    self.changed.set()
                return
        waiting = [t for t in idle if t["state"] == "waiting"]
        if not waiting:
            return
        if row["used"] >= row["max_approvals"]:
            # The last ticket may still be opening its runner. Let it reach the claim.
            if any(t["run_id"] in self.dispatch.tasks for t in group["tasks"]):
                return
            raise Conflict("本轮代批次数已用完")
        # A fast member's next operation goes behind older approvals from its siblings.
        def since(member):
            return self.db.execute("SELECT max(seq) FROM events WHERE run_id=? AND kind='state'",
                                   (member["run_id"],)).fetchone()[0]
        await self.approve(row, spec, min(waiting, key=since))

    async def step(self, row):
        key = row["id"]
        try:
            await self.advance(row)
        except Conflict as exc:
            self.end(key, "attention", str(exc))
        except GatewayFailure:
            self.end(key, "attention", "自主规划未取得可用的模型回执")
        except (OSError, ValueError):
            self.end(key, "attention", "无法核验隔离工作树或规划结果")
        finally:
            self.advancing.pop(key, None)

    async def run(self):
        # Model planning and Git verification in one group must not block other leases.
        while not self.dispatch.closing:
            self.changed.clear()
            rows = self.active()
            delay = 5 if rows else None
            for row in rows:
                key = row["id"]
                start = json.loads(row["spec"])["started_at"]
                remaining = min(start, row["expires_at"]) - time.time()
                if remaining > 0:
                    delay = min(delay, remaining)
                    continue
                if key not in self.advancing:
                    self.advancing[key] = asyncio.create_task(self.step(row), name="watch-" + key)
                else:
                    self.can_dispatch(key)
            try:
                async with asyncio.timeout(delay):
                    await self.changed.wait()
            except TimeoutError:
                pass
