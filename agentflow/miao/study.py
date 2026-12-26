"""Workspace study state. Receipts are evidence, never approvals or shell arguments."""
import asyncio
import json
import re

from . import delivery, recursive_plan, repo_plan, semantic
from .learning import Learning
from .clients import encode
from .store import Conflict

TIERS = {
    "read": ("qwen4",),
    "examples": ("k3.2-flash", "qwen4"),
    "review": ("gpt-6.1-terra", "gpt-6.2-sol", "qwen4"),
    "design": ("gpt-6.2-sol", "gpt-6.1-terra", "qwen4"),
}


def assign(task, available=("qwen4",), *, synthetic=False, remaining=None, tokens=(4096, 1024)):
    """Only synthetic, explicitly enabled jobs can leave the machine. Never issue a request here."""
    from .routing import _quote
    lane = task.get("lane", "read")
    if lane not in TIERS:
        raise ValueError("unknown study lane")
    if task.get("status") == "failed" or task.get("failures", 0) >= 2:
        lane, reason = "review", "失败证据需要独立复核"
    elif lane == "read" and (task.get("cyclic") or len(task.get("depends_on", ())) >= 6):
        lane, reason = "design", "循环依赖或多前置任务"
    else:
        reason = {"read":"局部源码核验", "examples":"批量生成合成样例",
                  "review":"独立检查覆盖缺口", "design":"跨模块方案设计"}[lane]
    if not synthetic and lane != "read":
        reason += "，源码留在本机"
    choices = TIERS[lane] if synthetic else TIERS["read"]
    for model in choices:
        if model not in available:
            continue
        meta = available[model] if isinstance(available, dict) else {}
        if meta.get("retry_at") or (meta.get("window_tokens") and sum(tokens) > meta["window_tokens"]):
            continue
        if model.startswith("gpt-") and not meta.get("via_proxy"):
            continue
        cost = 0 if model == "qwen4" or meta.get("subscription") else _quote(meta.get("price"), *tokens)
        if remaining is not None and (cost is None or cost > remaining):
            continue
        if model != choices[0]:
            reason += "，首选受预算或可用性限制"
        return {"lane":lane,"model":model,"reason":reason,"estimated_micros":cost}
    raise Conflict("no eligible study model")


def validate_report(data):
    if data.get("schema") != "miao.semantic.v1" or not isinstance(data.get("bindings"), dict):
        raise ValueError("expected a semantic report")
    for digest in (data["fingerprint"], data["bindings"]["snapshot"]):
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("invalid fingerprint")
    totals = semantic.totals(data["groups"])
    if any(type(data.get(k)) is not int or data[k] != v for k, v in totals.items()):
        raise ValueError("semantic summary differs from groups")
    name = data.get("suite")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("missing suite")
    examples = data.get("examples", [])
    if not isinstance(examples, list) or bool(totals["failed"]) != bool(examples):
        raise ValueError("inconsistent failure examples")
    if len(examples) > totals["failed"] or any(not isinstance(x, dict) or
            not data["groups"].get(x.get("group"), {}).get("failed") for x in examples):
        raise ValueError("failure examples must belong to failing groups")
    smallest = min((str(x["case"])[:240] for x in examples), key=len, default="")
    return dict(totals, suite=name, smallest=smallest, fingerprint=data["fingerprint"], origin="owner")


def _inspect(root, plan, capacity):
    # Read only the dependency-ready wave. A leaf that cannot fit receives no partial credit.
    feedback = []
    for item in plan["leaves"]:
        if item["status"] != "ready":
            continue
        if item["bytes"] > capacity:
            status, detail = "failed", f"need {item['bytes']} bytes, available {capacity}"
        else:
            recursive_plan.read_leaf(root, item)
            status, detail = "ok", item["sha256"]
        feedback.append({"id":item["id"],"status":status,"result":detail})
    return feedback


class Study:
    def __init__(self, store, root):
        self.store, self.root = store, root
        self.lock = asyncio.Lock()
        self.inventory = None
        self.learning = Learning(store)
        store.db.execute("""CREATE TABLE IF NOT EXISTS project_delivery(
            snapshot TEXT PRIMARY KEY, revision INTEGER NOT NULL, receipt TEXT NOT NULL)""")
        store.db.execute("""CREATE TABLE IF NOT EXISTS project_study(
            id INTEGER PRIMARY KEY CHECK(id=1), snapshot TEXT NOT NULL,
            revision INTEGER NOT NULL, checkpoint TEXT, semantic TEXT)""")

    def _save(self, snapshot, revision, checkpoint, receipt):
        with self.store.db:
            self.store.db.execute("INSERT OR REPLACE INTO project_study VALUES(1,?,?,?,?)",
                (snapshot,revision,encode(checkpoint) if checkpoint else None,encode(receipt) if receipt else None))

    async def request(self, action, data):
        """Serialize revisions and validate against a fresh inventory on every request."""
        if action == "study" and data:
            raise ValueError("study reads the saved checkpoint only")
        async with self.lock:
            saved = self.store.db.execute("SELECT * FROM project_study WHERE id=1").fetchone()
            # Recheck every source byte on write. An unchanged delivery needs no new symbol graph.
            if action == "delivery" and self.inventory and self.inventory["snapshot"] == data["snapshot"]:
                await asyncio.to_thread(recursive_plan.verify_inventory, self.root, self.inventory)
                report = self.inventory
            else:
                report = await asyncio.to_thread(repo_plan.plan, self.root)
                self.inventory = report
            snapshot = report["snapshot"]
            same = saved and saved["snapshot"] == snapshot
            revision = saved["revision"] if saved else 0
            checkpoint = json.loads(saved["checkpoint"]) if same and saved["checkpoint"] else None
            receipt = json.loads(saved["semantic"]) if same and saved["semantic"] else None
            row = self.store.db.execute("SELECT * FROM project_delivery WHERE snapshot=?", (snapshot,)).fetchone()
            if action == "delivery":
                if data["snapshot"] != snapshot:
                    raise Conflict("delivery source changed")
                payload = data["delivery"]
                delivery.validate(payload)
                if payload["revision"] != (row["revision"] if row else 0) + 1:
                    raise Conflict("delivery revision changed")
                with self.store.db:
                    self.store.db.execute("INSERT OR REPLACE INTO project_delivery VALUES(?,?,?)",
                                          (snapshot,payload["revision"],encode(payload)))
                    self.learning.record(snapshot,payload)
                return {"revision":payload["revision"],"state":payload["state"]}
            if action == "learning":
                return self.learning.view(snapshot)
            if action == "semantic":
                receipt = validate_report(data)
                if data["bindings"]["snapshot"] != snapshot:
                    raise Conflict("semantic report belongs to another source snapshot")
            else:
                if action == "advance":
                    data = dict(data)
                    rounds = data.pop("rounds", 1)
                    capacity = data.pop("capacity", 4096)
                    if ("feedback" in data or type(rounds) is not int or not 1 <= rounds <= 128 or
                            type(capacity) is not int or not 64 <= capacity <= repo_plan.SLICE_BYTES):
                        raise ValueError("invalid local study capacity or wave count")
                if data.keys() - {"budget","max_splits","max_depth","feedback","revision","reset","snapshot"}:
                    raise ValueError("unknown planning option")
                if type(data.get("revision", revision)) is not int or type(data.get("reset", False)) is not bool:
                    raise ValueError("expected integer revision and boolean reset")
                if data.get("revision", revision) != revision or data.get("snapshot", snapshot) != snapshot:
                    raise Conflict("study revision changed")
                if data.get("feedback") and (not checkpoint or data.get("reset") or "revision" not in data):
                    raise Conflict("feedback requires the current plan and its revision")
                options = dict(data)
                if checkpoint and data.get("reset") is not True:
                    options["checkpoint"] = checkpoint
                result = await asyncio.to_thread(recursive_plan.plan, self.root, options, report=report)
                checkpoint = result["checkpoint"]
            if action == "advance":
                waves = []
                for _ in range(rounds):
                    if not result["ready"]:
                        break
                    feedback = await asyncio.to_thread(_inspect, self.root, result, capacity)
                    result = await asyncio.to_thread(recursive_plan.plan, self.root,
                        {"checkpoint":checkpoint, "feedback":feedback}, report=report)
                    checkpoint = result["checkpoint"]
                    waves.append(len(feedback))
                    revision += 1
                    self._save(snapshot, revision, checkpoint, receipt)
                return {"snapshot":snapshot, "revision":revision, "summary":result["summary"], "waves":waves}
            if action == "study":
                tasks = [{k:t[k] for k in ("id","lines","depends_on","status")} |
                         {"path":t["files"][0],"leaves":len(t["leaves"])} | assign(t) for t in result["tasks"]]
                return {"snapshot":snapshot,"revision":revision,"tasks":tasks,"summary":result["summary"],
                        "memory":self.store.memory.counts(),"semantic":receipt,
                        "delivery":json.loads(row["receipt"]) if row else None}
            self._save(snapshot, revision+1, checkpoint, receipt)
            if action == "semantic":
                return receipt | {"revision":revision+1}
            return result | {"revision":revision+1}
