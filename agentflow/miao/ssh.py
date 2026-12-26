"""Approved SSH profiles over isolated connections, without implicit retries."""
import asyncio
import json
from pathlib import Path
import re

import asyncssh


OUTPUT_LIMIT = 4096  # bytes per stream


class SSHOutcomeUnknown(RuntimeError):
    """Execution may have begun. The caller must reconcile instead of retrying."""


async def _read(stream, limit):
    # Drain both streams to EOF, even when the retained prefix has filled up.
    data = bytearray()
    truncated = False
    while chunk := await stream.read(8192):
        remaining = limit - len(data)
        data.extend(chunk[:remaining])
        truncated |= len(chunk) > remaining
    return data.decode("utf-8", errors="replace"), truncated


class SSHExecutor:
    def __init__(self, config_path: Path):
        path = Path(config_path).resolve()
        self.targets = json.loads(path.read_text(encoding="utf-8-sig"))["targets"]
        for name, target in self.targets.items():
            if not name.startswith("ssh:") or not name[4:]:
                raise ValueError("Expected ssh:<target>")
            target.setdefault("port", 22)
            target.setdefault("timeout", 15)
            if not target["host"] or not target["username"] or not target["timeout"] > 0:
                raise ValueError("Expected SSH host, username and positive command timeout")
            for field in ("identity_file", "known_hosts"):
                target[field] = str(path.parent / target[field])
            if not all(isinstance(v, str) and v.strip() for v in target.setdefault("profiles", {}).values()):
                raise ValueError("SSH profiles require fixed commands")
            if jobs := target.get("jobs"):
                if not jobs["command"].strip():
                    raise ValueError("Expected a fixed SSH jobs entry point")
                for spec in jobs["profiles"].values():
                    argv = spec["argv"]
                    if not (isinstance(argv, list) and argv and all(isinstance(x, str) for x in argv)
                            and argv[0] and spec["timeout"] > 0):
                        raise ValueError("Expected fixed job argv and positive timeout")

    def catalog(self):
        return {name: list(t["profiles"]) for name, t in self.targets.items() if t["profiles"]}

    def job_catalog(self):
        return {name: list(t["jobs"]["profiles"]) for name, t in self.targets.items() if t.get("jobs")}

    def describe_job(self, name, args):
        start = name == "ssh_job_start"
        if name not in ("ssh_job_start", "ssh_job_status", "ssh_job_kill"):
            return None
        if args.keys() != {"target", "profile" if start else "job_id"} or not all(
                isinstance(v, str) for v in args.values()):
            return None
        t = self.targets.get(args["target"])
        if not t or not (jobs := t.get("jobs")):
            return None
        binding = {**args, "host": t["host"], "port": t["port"], "username": t["username"],
                   "command": jobs["command"], "timeout": t["timeout"]}
        if start:
            if spec := jobs["profiles"].get(args["profile"]):
                return binding | {"spec": spec}
        elif re.fullmatch("[0-9a-f]{32}", args["job_id"]):
            return binding

    async def _request_job(self, op, name, args):
        binding = self.describe_job(name, args)
        if not binding:
            return {"status": "failed", "error": "invalid_arguments"}
        target = args["target"]
        request = {"name": name, "job_id": args.get("job_id", op)}
        if name == "ssh_job_start":
            request.update(profile=args["profile"], spec=binding["spec"])
        reply = await self._command(target, binding["command"], json.dumps(request).encode())
        if "result" not in reply:
            return reply
        if reply["status"] != "ok" or reply["result"]["truncated"]:
            raise SSHOutcomeUnknown()
        try:
            value = json.loads(reply["result"]["stdout"])
        except ValueError as exc:
            raise SSHOutcomeUnknown() from exc
        if "error" in value:
            return {"status": "failed", "error": value["error"]}
        if value.get("job_id") != request["job_id"]:
            raise SSHOutcomeUnknown()
        return {"status": "ok", "result": value | {"target": target, "reconciled": False}}

    async def reconcile_job(self, op, name, args):
        """After a lost receipt, ask only for status. Missing jobs are not proof of failure."""
        query = {"target": args["target"], "job_id": args.get("job_id", op)}
        try:
            reply = await self._request_job(op, "ssh_job_status", query)
        except SSHOutcomeUnknown:
            return None
        if reply["status"] != "ok":
            return None
        result = reply["result"]
        if name == "ssh_job_start" and result["profile"] != args["profile"]:
            return None
        if name == "ssh_job_kill" and not result["cancel_requested"] and result["state"] in (
                "queued", "running", "unknown"):
            return None
        result["reconciled"] = True
        return reply

    async def execute_job(self, op, name, args, approved):
        if name != "ssh_job_status" and approved is not True:
            return {"status": "denied", "error": "approval_required"}
        try:
            return await self._request_job(op, name, args)
        except SSHOutcomeUnknown:
            if name == "ssh_job_status":
                return {"status": "failed", "error": "ssh_job_status_unavailable"}
            if receipt := await self.reconcile_job(op, name, args):
                return receipt
            raise

    def describe(self, target, profile):
        t = self.targets.get(target)
        if t and profile in t["profiles"]:
            return {"target": target, "profile": profile, "command": t["profiles"][profile],
                    "host": t["host"], "port": t["port"], "username": t["username"],
                    "timeout": t["timeout"]}

    async def execute(self, target, profile, approved):
        if approved is not True:
            return {"status": "denied", "error": "approval_required"}
        spec = self.describe(target, profile)
        if not spec:
            return {"status": "failed", "error": "unknown_ssh_profile"}
        return await self._command(target, spec["command"])

    async def _command(self, target, command, payload=None):
        t = self.targets[target]
        try:
            conn = await asyncssh.connect(
                t["host"], t["port"], username=t["username"], config=None, agent_path=None,
                client_keys=[t["identity_file"]], known_hosts=t["known_hosts"],
                preferred_auth="publickey", disable_trivial_auth=True, connect_timeout=5,
                gss_host=None, x509_trusted_certs=None, x509_trusted_cert_paths=[])
        except asyncssh.HostKeyNotVerifiable:
            return {"status": "failed", "error": "ssh_host_key_mismatch"}
        except asyncssh.PermissionDenied:
            return {"status": "failed", "error": "ssh_auth_failed"}
        except (asyncssh.Error, OSError, ValueError):
            return {"status": "failed", "error": "ssh_connect_failed"}

        async with conn:
            try:
                async with asyncio.timeout(t["timeout"]):
                    proc = await conn.create_process(command, encoding=None, input=payload, stdin=asyncssh.DEVNULL)
                    out, err = await asyncio.gather(_read(proc.stdout, 65536 if payload else OUTPUT_LIMIT),
                                                    _read(proc.stderr, OUTPUT_LIMIT))
                    await proc.wait_closed()
            except asyncssh.ChannelOpenError:
                return {"status": "failed", "error": "ssh_command_rejected"}
            except (asyncssh.Error, OSError) as exc:
                raise SSHOutcomeUnknown() from exc
            code = proc.exit_status
            if code is None:
                raise SSHOutcomeUnknown()
            result = {"exit_code": code, "stdout": out[0], "stderr": err[0],
                      "truncated": out[1] or err[1]}
            return {"status": "ok" if code == 0 else "failed", "result": result}
