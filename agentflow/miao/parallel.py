"""Persist the dependency graph. Every executing member is a normal isolated run."""
import asyncio
import json
import re
import time

from . import adaptive, merge, provenance, quality, test_profiles
from .isolation import inspect_worktree, sha
from .clients import encode
from .orchestration import (Planner, alias, check_decomposition, diagnose, failed_member, graph, leaf_ids,
                            previous_edits, replacement, subgraph, validate_models)
from .store import Conflict, fingerprint, uid

TERMINAL = {"completed", "blocked", "cancelled"}


def ancestors(tasks):
    result = {}
    for task in tasks:
        deps = set(task["depends_on"])
        result[task["id"]] = deps.union(*(result[d] for d in deps))
    return result


def passed(item):
    return item["state"] == "completed" and item["verdict"] == "pass"


def failed(item):
    return item["state"] in TERMINAL and not passed(item) or item["state"] == "unknown"


def splice(tasks, decision):
    """Replace one failed node. Only roots inherit inputs and only leaves feed consumers."""
    old = decision["original"]
    del tasks[old["id"]]
    for child in decision["tasks"]:
        tasks[child["id"]] = child | {"depends_on": child["depends_on"] or decision.get("inherits", old["depends_on"])}
    for key in decision["downstream"]:
        parents = tasks[key]["depends_on"]
        deps = [dep for p in parents for dep in (decision["leaves"] if p == old["id"] else [p])]
        tasks[key] = tasks[key] | {"depends_on": deps}


class Parallel:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.store = dispatch.store
        self.spaces = dispatch.engine.spaces
        self.isolation = self.spaces.isolated
        self.lock = asyncio.Lock()
        self.plan = Planner(dispatch.engine).plan
        self.spaces.parallel = self
        dispatch.on_finish = self.finished

    def members(self, gid):
        rows = self.store.db.execute("""SELECT run_id,json_extract(body,'$.task') FROM events
            WHERE kind='parallel' AND json_extract(body,'$.id')=? ORDER BY seq""", (gid,))
        return {task: rid for rid, task in rows}

    def item(self, rid):
        if not rid:
            return dict(run_id=None, session=None, state="queued", verdict=None, files=[], pending=None, error=None)
        s = self.store
        run = s.run(rid)
        pending = s.pending(rid) if run["state"] == "waiting" else None
        review = s.last(rid, "review") or {}
        error = None
        if run["state"] in ("blocked", "unknown"):
            error = s.view(rid).get("failure", {}).get("reason", run["state"])
        elif run["state"] == "completed" and review.get("verdict") != "pass":
            error = review.get("summary", "review failed")
        return dict(run_id=rid, session=run["session"], state=run["state"], verdict=review.get("verdict"),
                    files=sorted(s.allowed_files(rid)), published=bool(s.last(rid, "published")),
                    pending=json.loads(pending["body"])["name"] if pending else None, error=error)

    def has_changes(self, tasks):
        # Derive a net-zero chain from version receipts, without opening the trees on every poll.
        original, tips = {}, {}
        deps = ancestors(tasks)
        for task in tasks:
            first, final = {}, {}
            for change in self.store.records(task["run_id"], "isolated_change"):
                for f in change["files"]:
                    path = f["path"]
                    original.setdefault(path, f["before_sha256"])
                    first.setdefault(path, f["before_sha256"])
                    final[path] = f["sha256"]
            for path, version in final.items():
                if version == first[path]:
                    continue
                branch = tips.setdefault(path, {})
                for parent in deps[task["id"]]:
                    branch.pop(parent, None)
                branch[task["id"]] = version
        return any(v != original[path] for path, branch in tips.items() for v in branch.values())

    def state(self, tasks, integration):
        if integration:
            if integration["published"]:
                return "published"
            if passed(integration):
                return "reviewed"
            if failed(integration):
                return "blocked"
            return "paused" if integration["state"] == "paused" else "integrating"
        if all(map(passed, tasks)):
            return "ready_to_merge" if self.has_changes(tasks) else "reviewed"
        if any(t["run_id"] in self.dispatch.tasks for t in tasks):
            return "running"
        if any(t["state"] == "waiting" for t in tasks):
            return "waiting"
        if any(t["state"] in ("ready", "paused") or adaptive.pending(t) for t in tasks):
            return "paused"
        # A restart can happen after persisting a replacement but before
        # assigning its run. An unrelated failed member must not hide resume.
        done = {t["id"] for t in tasks if passed(t)}
        if any(t["state"] == "queued" and set(t["depends_on"]) <= done for t in tasks):
            return "paused"
        return "blocked" if any(map(failed, tasks)) else "running"

    def view(self, gid, *, details=True):
        row = self.store.db.execute("SELECT spec,state FROM parallel_groups WHERE id=?", (gid,)).fetchone()
        if not row:
            raise KeyError(gid)
        original = json.loads(row["spec"])
        revisions = original.get("retries", [])
        amendments = original.get("amendments", [])
        decompositions = original.get("decompositions", [])
        decisions = sorted(revisions + amendments + decompositions, key=lambda r: r.get("revision", 0))
        latest = {t["id"]: t for t in original["tasks"]}
        history = {}
        origins = {}
        for entry in decisions:
            if "decomposition_id" in entry:
                splice(latest, entry)
                origins.update({t["id"]: entry["original"]["id"] for t in entry["tasks"]})
            elif "run_id" in entry:
                key = entry["task"]["id"]
                history.setdefault(key, []).append((latest[key], entry))
                latest[key] = entry["task"]
            else:
                latest.update({t["id"]: t for t in entry["add"]})
                for key, deps in entry["dependencies"].items():
                    latest[key] = latest[key] | {"depends_on": deps}
        spec = graph(original | {"tasks": list(latest.values())})
        spec["revision"] = len(decisions)
        spec["automations"] = [r["automation"] for r in decisions if r.get("automation")]
        spec["retries_left"] = spec["max_retries"] - len(revisions) - len(decompositions)
        spec["retired_task_ids"] = [entry["original"]["id"] for entry in decompositions]
        spec["decomposition_limit"] = min(4, 7 - len(latest)) if len(latest) < 6 else 0
        runs = self.members(gid)
        integration = self.item(runs.pop(None)) if None in runs else None
        archived = {r["run_id"] for r in revisions}
        tasks = {}
        for task in spec["tasks"]:
            key = task["id"]
            rid = runs.get(key)
            # A replacement can still be queued after a restart or while its new parents run.
            item = task | self.item(None if rid in archived else rid)
            if key in origins:
                item["decomposed_from"] = origins[key]
            past = history.get(key, [])
            item.update(attempt=len(past) + 1, can_retry=False, analysis=None,
                        strategy=past[-1][1].get("strategy") if past and past[-1][1].get("automatic") else None)
            if details:
                item["history"] = [prior | self.item(r["run_id"]) | {
                    "analysis": r["analysis"], "automatic": r.get("automatic", False), "strategy": r.get("strategy"),
                    "revision": r.get("revision"), "repair_id": r.get("repair", {}).get("repair_id")} for prior, r in past]
            if item["run_id"] and failed(item):
                item["analysis"] = diagnose(self.store, item)
                item["can_retry"] = (row["state"] == "open" and not integration and spec["retries_left"] > 0
                                     and item["state"] != "cancelled" and not self.store.pending(rid)
                                     and item["analysis"]["kind"] != "unknown" and rid not in self.dispatch.tasks)
                if spec["auto_retry"] and item["analysis"]["kind"] == "test":
                    decision = adaptive.decision(item, past, spec, self.store.last(rid, "approval") or {})
                    if decision and (item["can_retry"] or decision["mode"] == "stop"):
                        item["strategy"] = decision
            tasks[key] = item
        editable = row["state"] == "open" and not integration and not any(t["state"] == "unknown" for t in tasks.values())
        for item in tasks.values():
            item["can_decompose"] = editable and item["can_retry"] and spec["decomposition_limit"] >= 2
            item["can_rewire"] = editable and not item["run_id"] and item["attempt"] == 1
            if not item["run_id"]:
                if row["state"] != "open":
                    item["state"] = "cancelled"
                elif any(failed(tasks[p]) for p in item["depends_on"]):
                    item.update(state="blocked", error="前置任务未通过复核")
        spec["can_revise"] = editable and (len(tasks) < 6 or any(t["can_rewire"] for t in tasks.values()))
        spec.update(id=gid, tasks=list(tasks.values()), integration=integration,
                    state=self.state(tasks.values(), integration) if row["state"] == "open" else row["state"])
        spec["verifications"] = [provenance.verification(self.store, action, tasks)
                                 for action in spec["automations"] if "proof" in action]
        if details:
            spec["amendments"] = amendments
            spec["decompositions"] = decompositions
            for kind, field in (("repair", "repairs"), ("decompose", "decomposition_previews")):
                previews = self.store.db.execute("""SELECT result FROM parallel_plans WHERE message_id GLOB ?
                    AND json_extract(result,'$.task') IS NOT NULL ORDER BY rowid DESC LIMIT 12""", (f"{kind}:{gid}:*",))
                spec[field] = [json.loads(r[0]) for r in previews]
            spec["quality"] = quality.summary(self.store, sorted(archived | set(runs.values())))
            if "planner" in original:
                spec["planner"] = original["planner"]
        return spec

    def recent(self):
        rows = self.store.db.execute("SELECT id FROM parallel_groups ORDER BY rowid DESC LIMIT 50")
        return [self.view(r[0], details=False) for r in rows]

    async def create(self, data):
        mid, spec = data["message_id"], graph(data)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", mid):
            raise ValueError("invalid message_id")
        async with self.lock:
            previous = self.store.db.execute("SELECT id,spec FROM parallel_groups WHERE message_id=?", (mid,)).fetchone()
            if previous:
                if graph(json.loads(previous["spec"])) != spec:
                    raise Conflict("parallel message_id reused with different content")
                return self.view(previous["id"])
            test_profiles.action(spec["test_profile"])
            await validate_models(self.dispatch.engine, spec)
            preview = self.store.db.execute("SELECT result FROM parallel_plans WHERE message_id=?", (mid,)).fetchone()
            if preview and preview["result"]:
                plan = json.loads(preview["result"])
                if "model" in plan:
                    spec["planner"] = {k: plan[k] for k in ("request_id", "model", "usage", "evidence")}
            gid = uid()
            await asyncio.to_thread(self.isolation.create, gid)
            with self.store.db:
                self.store.db.execute("INSERT INTO parallel_groups VALUES(?,?,?,'open')", (gid, mid, encode(spec)))
            if not spec.get("deferred"):
                self.tick(gid)
            return self.view(gid)

    def finished(self, rid):
        link = self.store.last(rid, "parallel")
        if link and link["task"]:
            self.tick(link["id"], finished=rid)

    @staticmethod
    def autonomy_policy(group, raw):
        if raw is None:
            return None
        if (not isinstance(raw, dict) or raw.keys() - {"planner", "rewire", "decompose", "takeover"}
                or any(type(raw.get(k, False)) is not bool for k in ("rewire", "decompose"))):
            raise ValueError("自主调度授权格式无效")
        if not group["auto_retry"] or group["max_retries"] < 3 or not group["retries_left"]:
            raise Conflict("自主调度需要启用自动重试，初始额度至少 3 次，且仍有余量")
        if any(not t.get("model") for t in group["tasks"]):
            raise Conflict("自主调度需要为所有成员明确指定执行模型")
        policy = {"planner": alias(raw.get("planner")), "rewire": raw.get("rewire", False),
                  "decompose": raw.get("decompose", False), "takeover": alias(raw.get("takeover"))}
        if not policy["planner"] or not (policy["rewire"] or policy["decompose"] or policy["takeover"]):
            raise ValueError("请指定规划模型并明确允许的自主操作")
        return policy

    async def adapt(self, gid, policy, watch_id, guard):
        """Use one approved failure to replace only its branch. Each await may revoke the grant."""
        if not policy or self.dispatch.closing:
            return False
        group = self.view(gid, details=False)
        if group["state"] != "blocked" or any(t["state"] == "unknown" for t in group["tasks"]):
            return False
        item = next((t for t in group["tasks"] if t["can_retry"] and t["strategy"]
                     and t["strategy"]["run_id"] == t["run_id"] and t["strategy"]["mode"] == "stop"
                     and t["strategy"]["streak"] >= 3), None)
        if not item:
            return False
        policy = self.autonomy_policy(group, policy)
        rid, parents = item["run_id"], item["depends_on"]
        job = item["analysis"]["test"]["job_id"]
        worker = policy["takeover"] or item["model"]
        ancestry = ancestors(group["tasks"])
        ref = {"task": item["id"], "run_id": rid}
        ticket = self.store.last(rid, "watch_approval") or {}
        if ticket.get("watch_id") != watch_id or ticket.get("operation_id") != job:
            raise Conflict("失败检查不属于当前值守轮次")

        def current():
            if self.dispatch.closing or not guard():
                raise Conflict("值守授权已结束")
            latest = self.view(gid)
            target = failed_member(latest, ref)
            op = self.store.db.execute("SELECT * FROM operations WHERE id=? AND run_id=?", (job, rid)).fetchone()
            if (latest["revision"] != group["revision"] or latest["state"] != "blocked"
                    or target["analysis"] != item["analysis"] or target["strategy"] != item["strategy"]
                    or not op or op["state"] != "failed" or self.store.watch_grant(op) != watch_id
                    or ticket != self.store.last(rid, "watch_approval") or op["fingerprint"] != ticket["fingerprint"]
                    or op["fingerprint"] != fingerprint(self.store.scope, rid, job, json.loads(op["body"]))):
                raise Conflict("任务图或失败检查回执已改变")
            return latest

        current()
        watch = self.dispatch.engine.watch.view(gid, detail=False)
        # Reserve the minimum edit and test approvals for each remaining delivery.
        slots = (watch["max_approvals"] - watch["used"]) // 2 - sum(
            not t["run_id"] for t in group["tasks"])
        split = policy["decompose"] and item["can_decompose"] and slots >= 2
        sources = []
        if policy["rewire"] and group["test_profile"] == "python_unittest":
            for t in group["tasks"]:
                if passed(t) and t["id"] not in ancestry[item["id"]]:
                    check = self.store.last(t["run_id"], "test_result") or {}
                    if check.get("scope") == "full" and quality.passed(check):
                        sources.append((t["id"], t["run_id"], self.store.allowed_files(t["run_id"])))
        proof = None
        if sources:
            check = self.store.last(rid, "test_result")
            try:
                proof = await inspect_worktree(provenance.trace, self.isolation, gid, rid,
                                                check.get("stderr_tail") or "", self.store.allowed_files(rid), sources)
            except (SyntaxError, UnicodeError, RecursionError):
                pass  # Unsupported source cannot establish a dependency.
        proof = proof or {"test": "", "inputs": []}
        proof["cause_key"] = item["analysis"]["cause"]["key"]
        inputs = provenance.minimal(proof["inputs"], ancestry)
        if not inputs and not split and worker == item["model"]:
            raise Conflict("没有足够的失败证据可以自动补充依赖，请核对测试与前置成果")
        if slots < 1:
            raise Conflict("剩余审批额度不足以完成接手任务和下游验收")
        current()
        # The same watch, graph revision and receipt use one persisted planning request across restarts.
        mid = "auto_" + fingerprint(watch_id, group["revision"], rid, job, ticket["fingerprint"])
        if inputs and not split:
            plan = {"planner_model": "scheduler", "reason": provenance.summary(proof)}
        else:
            plan = await self.plan(ref | {"message_id": mid, "model": policy["planner"]},
                                   gid=gid, read_group=current, decompose=split, inputs=inputs, proof=proof)
            if len(plan.get("tasks", [])) > slots:
                raise Conflict("拆分所需审批超过剩余额度，已保留原任务")
        deps = parents + inputs
        action = ref | {"watch_id": watch_id, "job_id": job, "kind": "decompose" if split else "retry",
                        "proof": proof,
                        "planner": plan["planner_model"], "reason": plan["reason"], "from_model": item["model"],
                        "model": worker, "before": parents, "depends_on": deps,
                        "children": [t["id"] for t in plan.get("tasks", [])]}
        # Never hold the graph lock during a catalog lookup. The only allowed worker is pinned below.
        current()
        await validate_models(self.dispatch.engine, group | {"tasks": [{"model": worker}]})
        async with self.lock:
            latest = current()
            if split:
                children = [t | {"model": worker} for t in plan["tasks"]]
                await self.decompose(latest, ref | {"decomposition_id": plan["decomposition_id"], "tasks": children},
                                     action=action)
            elif "repair_id" in plan:
                await self.retry(latest, ref | {"repair_id": plan["repair_id"], "model": worker},
                                 action=action)
            else:
                await self.retry(latest, ref | {"depends_on": deps, "model": worker}, action=action)
        return True

    def recover(self, gid):
        """Bridge a crash after a committed review but before its finish callback."""
        if self.dispatch.closing:
            return 0
        group = self.view(gid, details=False)
        pending = [t["run_id"] for t in group["tasks"] if adaptive.pending(t)]
        for rid in pending[:group["retries_left"]]:
            self.tick(gid, finished=rid)
        return min(len(pending), group["retries_left"])

    def tick(self, gid, *, finished=None, start=False):
        """Synchronous scheduling: no concurrent callbacks can claim the same member."""
        group = self.view(gid, details=False)
        if group["state"] in ("cancelled", "discarded") or group["integration"] or self.dispatch.closing:
            return
        if group.get("deferred") and not start and not self.members(gid):
            return
        if finished and group["auto_retry"] and group["retries_left"]:
            item = next((t for t in group["tasks"] if t["run_id"] == finished), None)
            if item and adaptive.pending(item):
                task = {k: item[k] for k in ("id", "text", "depends_on", "model") if k in item}
                self.replace_member(gid, item, task, automatic=True)
                group = self.view(gid, details=False)
        tasks = group["tasks"]
        done = {t["id"] for t in tasks if passed(t)}
        slots = group["concurrency"] - sum(1 for t in tasks if t["run_id"] and t["state"] not in TERMINAL)
        for task in tasks:
            if slots <= 0:
                break
            if task["state"] != "queued" or not set(task["depends_on"]) <= done:
                continue
            member = task["id"]
            # A newly added member must not inherit an existing chat with the same name.
            session = f"pa_{uid()}_{member}"
            selector = "model:" + task["model"] if task.get("model") else "role:code"
            rid, _ = self.store.create(session, gid, adaptive.instruction(task), selector, "isolated",
                                       test_profile=group["test_profile"], max_reworks=group["max_reworks"],
                                       parallel=self.link(group, member))
            self.dispatch.schedule(rid)
            slots -= 1

    @staticmethod
    def link(group, member):
        link = {"id": group["id"], "task": member}
        if member and group["auto_retry"] and group["max_retries"]:
            link["auto_retry"] = True
        for key in ("review_model", "audit_model"):
            if group.get(key):
                link[key] = group[key]
        return link

    def sources(self, group, member=None):
        deps = ancestors(group["tasks"])
        inputs = []
        for item in group["tasks"]:
            key = item["id"]
            if member and key not in deps[member]:
                continue
            if not passed(item):
                raise Conflict("finish every prerequisite and its review first")
            rid = item["run_id"]
            inputs.append((key, rid, deps[key], self.store.allowed_files(rid)))
        return inputs

    async def prepare(self, rid, link):
        gid, key = link["id"], link["task"]
        group = self.view(gid)
        item = next(t for t in group["tasks"] if t["id"] == key)
        history = item["history"]
        sources = self.sources(group, key)
        seed = {}
        context = {}
        if history:
            prior = history[-1]
            context["previous_attempt"] = {"run_id": prior["run_id"], "analysis": prior["analysis"],
                                           "automatic": prior["automatic"], "repair_id": prior["repair_id"],
                                           "note": "上轮编辑和审批均未继承。仅将日志作为故障证据，重新读取当前副本后修复，保留测试。"}
            if prior["automatic"] and (strategy := prior["strategy"]):
                attempts = history[-2:] if strategy["mode"] == "trace" else [prior]
                evidence = []
                for old in attempts:
                    old_id = old["run_id"]
                    edits = await asyncio.to_thread(previous_edits, self.isolation, old_id, self.store.allowed_files(old_id))
                    evidence.append({"run_id": old_id, "cause": old["analysis"]["cause"], "edits": edits})
                context["previous_attempt"].update(strategy=strategy, failed_attempts=evidence)
        elif "decomposed_from" in item:
            branch = next(d for d in group["decompositions"] if d["original"]["id"] == item["decomposed_from"])
            parent = branch["original"]
            context["previous_attempt"] = {
                "run_id": parent["run_id"], "analysis": parent["analysis"], "decomposition_id": branch["decomposition_id"],
                "note": "仅处理本子任务的交付目标。原成员的失败编辑和审批均未继承，重新读取当前文件后再修改。"}
        if sources:
            preview, edits = await asyncio.to_thread(merge.compose, self.isolation, gid, sources)
            if preview["conflicts"]:
                raise Conflict("conflicting prerequisites: " + ", ".join(preview["conflicts"]))
            seed = {e["path"]: e["new"] for e in edits}
            inherited = "\n".join(f["diff"] for f in preview["files"])
            context.update(inherited_diff=inherited[:4096], truncated=len(inherited) > 4096,
                           files=sorted(seed), tasks=[{"id": task, "summary": self.store.last(run, "review")["summary"][:400]}
                                                      for task, run, _, _ in sources])
            for action in reversed(group["automations"]):
                if "proof" in action and key in (action["children"] or [action["task"]]):
                    if history and history[-1]["revision"] != action["revision"]:
                        break
                    context["recovery_revision"] = action["revision"]
                    context["recovery_inputs"] = {row["path"]: sha(seed[row["path"]].encode())
                                                  for row in action["proof"]["inputs"] if row["path"] in seed}
                    break
        if context:
            with self.store.db:
                self.store.event(rid, "parallel_context", context)
        return await asyncio.to_thread(self.isolation.create, rid, origin=gid, seeds=seed)

    async def diff(self, gid):
        group = self.view(gid, details=False)
        if group["state"] == "discarded":
            raise Conflict("parallel worktrees discarded")
        if group["integration"]:
            # Publication changes the source. Keep the original preview for audit.
            return self.store.last(gid, "merge_preview")
        preview, _ = await asyncio.to_thread(merge.compose, self.isolation, gid, self.sources(group))
        return preview

    async def check(self, gid, binding, args):
        group = self.view(gid, details=False)
        choices = binding["resolutions"]
        if any(isinstance(choice, dict) for choice in choices.values()):
            preview = self.store.last(gid, "merge_preview")
            choices = {f["path"]: f["resolution"] for f in preview["files"] if "resolution" in f}
        proposal, _ = await asyncio.to_thread(merge.action, self.isolation, gid, self.sources(group), choices)
        return proposal["binding"] == binding and proposal["arguments"] == args

    def original(self, gid):
        row = self.store.db.execute("SELECT spec FROM parallel_groups WHERE id=?", (gid,)).fetchone()
        return json.loads(row["spec"])

    def append(self, gid, field, entry):
        # Keep the initial graph intact for idempotent resubmission of the start request.
        with self.store.db:
            original = self.original(gid)
            revision = 1 + sum(len(original.get(k, [])) for k in ("amendments", "retries", "decompositions"))
            entry = entry | {"revision": revision, "at": int(time.time())}
            if action := entry.get("automation"):
                action.update(revision=revision, at=entry["at"])
                self.store.event(action["run_id"], "autonomy", action)
            original.setdefault(field, []).append(entry)
            self.store.db.execute("UPDATE parallel_groups SET spec=? WHERE id=?", (encode(original), gid))

    async def revise(self, group, data):
        gid, mid, revision = group["id"], data["message_id"], data["revision"]
        added, rewired = data.get("add", []), data.get("dependencies", {})
        if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", mid) or type(revision) is not int
                or not isinstance(added, list) or not isinstance(rewired, dict) or not (added or rewired)
                or not data.keys() <= {"message_id", "revision", "add", "dependencies"}):
            raise ValueError("expected a graph amendment")
        for old in self.original(gid).get("amendments", []):
            if old["message_id"] == mid:
                if (old["revision"], old["add"], old["dependencies"]) != (revision + 1, added, rewired):
                    raise Conflict("amendment message_id reused with different content")
                return

        def check(snapshot):
            editable = {t["id"] for t in snapshot["tasks"] if t["can_rewire"]}
            if not snapshot["can_revise"] or snapshot["revision"] != revision or not rewired.keys() <= editable:
                raise Conflict("group changed or member has already started")

        check(group)
        tasks = [t | {"depends_on": rewired.get(t["id"], t["depends_on"])} for t in group["tasks"]]
        spec = graph(group | {"tasks": tasks + added})
        changed = set(rewired) | {t["id"] for t in added}
        if changed.intersection(group["retired_task_ids"]):
            raise Conflict("retired member id cannot be reused")
        await validate_models(self.dispatch.engine, spec | {"tasks": [t for t in spec["tasks"] if t["id"] in changed]})
        # A parent can finish and start a dependent while the gateway serves the catalog.
        check(self.view(gid, details=False))
        before = {t["id"]: t["depends_on"] for t in group["tasks"] if t["id"] in rewired}
        self.append(gid, "amendments", {"message_id": mid, "add": added, "dependencies": rewired, "before": before})
        self.tick(gid)

    def proposal(self, gid, kind, key):
        if not isinstance(key, str) or not key:
            raise ValueError("invalid proposal id")
        row = self.store.db.execute("""SELECT result FROM parallel_plans
            WHERE message_id GLOB ? AND request_id=?""", (f"{kind}:{gid}:*", key)).fetchone()
        result = json.loads(row[0]) if row and row[0] else {}
        if "task" not in result:
            raise Conflict("proposal unavailable")
        return result

    async def decompose(self, group, data, *, action=None):
        gid, key = group["id"], data["decomposition_id"]
        if data.keys() & {"repair_id", "text", "model", "depends_on"}:
            raise ValueError("configure the individual subtasks instead")
        plan = self.proposal(gid, "decompose", key)
        if (plan["task"], plan["run_id"]) != (data["task"], data["run_id"]):
            raise Conflict("decomposition belongs to another failed attempt")
        rows = data.get("tasks", plan["tasks"])
        for old in group["decompositions"]:
            if old["decomposition_id"] == key:
                if old["tasks"] != subgraph(old["original"], rows, plan["max_tasks"]):
                    raise Conflict("decomposition already confirmed with different content")
                return
        if plan["revision"] != group["revision"]:
            raise Conflict("decomposition stale; request a new preview")
        parent = failed_member(group, data)
        check_decomposition(group, parent)
        children = subgraph(parent, rows, group["decomposition_limit"])
        tasks = {t["id"]: t for t in group["tasks"]}
        if any(t["id"] in tasks or t["id"] in group["retired_task_ids"] for t in children):
            raise Conflict("subtask id must be new")
        decision = {k: plan[k] for k in ("decomposition_id", "reason", "planner_model", "downstream")}
        decision.update(original=parent | {"can_retry": False, "can_decompose": False},
                        tasks=children, leaves=leaf_ids(children))
        if action:
            decision.update(automatic=True, automation=action, inherits=action["depends_on"])
        splice(tasks, decision)
        graph(group | {"tasks": list(tasks.values())})
        if not action:
            await validate_models(self.dispatch.engine, group | {"tasks": children})
        current = self.view(gid, details=False)
        if current["revision"] != group["revision"]:
            raise Conflict("group changed during decomposition")
        check_decomposition(current, failed_member(current, data))
        self.append(gid, "decompositions", decision)
        self.tick(gid)

    async def retry(self, group, data, *, action=None):
        gid = group["id"]
        update = {k: data[k] for k in ("text", "depends_on", "model") if k in data}
        repair = {}
        if "repair_id" in data:
            key = data["repair_id"]
            if not isinstance(key, str) or not key:
                raise ValueError("invalid repair id")
            repair = {k: data[k] for k in ("repair_id", "task", "run_id")} | update
            for old in self.original(gid).get("retries", []):
                if old.get("repair", {}).get("repair_id") == key:
                    if old["repair"] != repair:
                        raise Conflict("repair already confirmed with different content")
                    return
            preview = self.proposal(gid, "repair", key)
            if (preview.get("revision") != group["revision"] or preview["task"] != data["task"]
                    or preview["run_id"] != data["run_id"]):
                raise Conflict("repair preview stale or unavailable")
            update = {k: preview[k] for k in ("text", "depends_on")} | update
        item = failed_member(group, data)
        task = replacement(group, item["id"], update)
        if not action:
            await validate_models(self.dispatch.engine, group | {"tasks": [task]})
        current = self.view(gid, details=False)
        if current["revision"] != group["revision"]:
            raise Conflict("group changed during retry")
        self.replace_member(gid, item, task, automatic=bool(action), repair=repair, action=action)
        self.tick(gid)

    def replace_member(self, gid, item, task, *, automatic, repair=None, action=None):
        record = {"run_id": item["run_id"], "analysis": item["analysis"],
                  "task": task, "automatic": automatic, "repair": repair or {}}
        if item["strategy"] and item["strategy"]["run_id"] == item["run_id"]:
            record["strategy"] = item["strategy"]
        if action:
            record["automation"] = action
            switched = action["from_model"] != action["model"]
            record["strategy"] = item["strategy"] | {
                "mode": "takeover" if switched else "rewire", "label": "模型接管" if switched else "调整前置依赖",
                "reason": "按新方案处理当前成员。先读取新副本，核对已通过的前置成果再改动。"}
        self.append(gid, "retries", record)

    async def command(self, gid, method, data):
        if method in ("repair", "decompose"):
            return await self.plan(data, gid=gid, read_group=lambda: self.view(gid, details=False),
                                   decompose=method == "decompose")
        async with self.lock:
            split = method == "retry" and "decomposition_id" in data
            group = self.view(gid, details=split)
            state = group["state"]
            if state == "discarded":
                raise Conflict("parallel worktrees discarded")
            runs = self.members(gid)
            if split:
                await self.decompose(group, data)
            elif method == "retry":
                if "tasks" in data:
                    raise ValueError("subtasks require a decomposition_id")
                await self.retry(group, data)
            elif method == "revise":
                await self.revise(group, data)
            elif method == "integrate":
                if state != "ready_to_merge":
                    raise Conflict("group not ready for integration")
                resolutions = data.get("resolutions", {})
                if not isinstance(resolutions, dict):
                    raise ValueError("invalid resolutions")
                sources = self.sources(group)
                proposal, preview = await asyncio.to_thread(merge.action, self.isolation, gid, sources, resolutions)
                info = self.isolation.info(gid)
                goals = [{"id": t["id"], "text": t["text"]} for t in group["tasks"]]
                decisions = {path: choice if isinstance(choice, str) else {"manual": True}
                             for path, choice in resolutions.items()}
                prompt = "整合 " + group["title"] + "。按成员交付目标复核最终差异。冲突文件按用户选择的成员版本或人工合并结果验收，" \
                    "不要求同时实现其余互斥方案。目标及冲突选择为 " + encode(
                    {"tasks": goals, "resolutions": decisions})
                self.store.create("merge_" + uid(), gid, prompt, "role:code", "isolated",
                                  test_profile=group["test_profile"], max_reworks=0,
                                  parallel=self.link(group, None),
                                  integration={"isolation": info, "action": proposal, "preview": preview})
                self.dispatch.schedule(gid)
            elif method == "resume":
                if state not in ("paused", "running", "waiting", "integrating"):
                    raise Conflict("group is not resumable")
                for rid in runs.values():
                    if rid not in self.dispatch.tasks and self.store.run(rid)["state"] in ("paused", "ready"):
                        await self.dispatch.prepare_resume(rid)
                        self.dispatch.schedule(rid)
                self.recover(gid)
                self.tick(gid, start=True)
            elif method == "cancel":
                if state not in ("running", "waiting", "paused", "ready_to_merge", "integrating"):
                    raise Conflict("group cannot be cancelled")
                with self.store.db:
                    self.store.db.execute("UPDATE parallel_groups SET state='cancelled' WHERE id=?", (gid,))
                    for rid in runs.values():
                        if self.store.run(rid)["state"] not in TERMINAL | {"unknown"}:
                            self.store.cancel_in_transaction(rid)
                for rid in runs.values():
                    self.dispatch.stop_cancelled(rid)
            elif method == "discard":
                if state not in ("reviewed", "published", "blocked", "cancelled", "ready_to_merge"):
                    raise Conflict("finish the group before discarding")
                async with self.spaces.lock:
                    historical = [old["run_id"] for old in self.original(gid).get("retries", [])]
                    await self.discard(gid, list(runs.values()) + historical)
            else:
                raise ValueError("unknown parallel command")
            return self.view(gid)

    def set_state(self, gid, state):
        with self.store.db:
            self.store.db.execute("UPDATE parallel_groups SET state=? WHERE id=?", (state, gid))

    async def discard(self, gid, runs):
        publication = self.store.last(gid, "publication")
        active = set(runs) | ({publication} if publication else set())
        if any(rid in self.dispatch.tasks or self.store.run(rid)["state"] not in TERMINAL for rid in active):
            raise Conflict("resolve all pending runs before discarding")
        for rid in [r for r in dict.fromkeys(runs) if r != gid] + [gid]:
            if rid != gid and self.store.last(rid, "discarded"):
                continue
            folder = self.isolation.home / rid
            for part in ("base", "work"):
                await self.spaces.lsp.close(folder / part)
            await asyncio.to_thread(self.isolation.discard, rid, missing_ok=True)
            if rid in active:
                with self.store.db:
                    self.store.event(rid, "discarded", True)
        self.spaces.index.cache_clear()
        self.set_state(gid, "discarded")
