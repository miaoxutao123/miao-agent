"""Loopback-only SSH service with ephemeral client and host keys."""
import asyncio
import json
import secrets
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import asyncssh


@asynccontextmanager
async def ssh_fixture(dir_path=None, *, jobs=False):
    host = asyncssh.generate_private_key("ssh-ed25519")
    client = asyncssh.generate_private_key("ssh-ed25519")
    marker = "SSH-" + secrets.token_hex(5)
    seen = []
    fixture = SimpleNamespace(marker=marker, seen=seen, job_requests=[], drop_status=False)

    class Server(asyncssh.SSHServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "miao" and key == client.convert_to_public()

    async def handle(process):
        # A closed set of test commands. Never forward SSH input to a shell.
        seen.append(process.command)
        if process.command == "miao-test probe":
            process.stdout.write(marker + "\n")
        elif process.command == "miao-test fail":
            process.stderr.write("test failure\n")
            process.exit(7)
            return
        elif process.command == "miao-test noisy":
            process.stdout.write("x" * 131072)
            process.stderr.write("y" * 131072)
        elif process.command == "miao-test timeout":
            await process.wait_closed()
            return
        elif process.command == "miao-test disconnect":
            process.channel.get_connection().abort()
            return
        elif jobs and process.command == "miao-test jobs":
            payload = await process.stdin.read()
            request = json.loads(payload)
            fixture.job_requests.append(request)
            helper = Path(__file__).resolve().parents[1] / "miao" / "remote_jobs.py"
            command = await asyncio.create_subprocess_exec(
                sys.executable, "-I", str(helper), str(fixture.jobs_config),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await command.communicate(payload.encode())
            if (request.get("profile") == "demo_disconnect" or
                    request["name"] == "ssh_job_status" and fixture.drop_status):
                process.channel.get_connection().abort()
                return
            process.stdout.write(out.decode())
            process.stderr.write(err.decode())
            process.exit(command.returncode)
            return
        else:
            process.exit(127)
            return
        process.exit(0)

    with TemporaryDirectory(dir=dir_path) as tmp:
        root = Path(tmp)
        client.write_private_key(root / "identity")
        async with asyncssh.create_server(Server, "127.0.0.1", 0, config=None, gss_host=None,
                                          server_host_keys=[host], process_factory=handle) as listener:
            port = listener.get_port()
            (root / "known_hosts").write_bytes(f"[127.0.0.1]:{port} ".encode() + host.export_public_key())
            profiles = ["probe", "fail", "noisy", "timeout", "disconnect"]
            target = {"host": "127.0.0.1", "port": port, "username": "miao",
                      "identity_file": "identity", "known_hosts": "known_hosts",
                      "timeout": 3, "profiles": {p: "miao-test " + p for p in profiles}}
            config = root / "ssh.json"
            if jobs:
                script = ("import sys,time; "
                          "open('starts.log','a').write(sys.argv[1]+'\\n'); "
                          "print(sys.argv[2],flush=True); time.sleep(float(sys.argv[3]))")
                specs = {}
                for name, delay, timeout in (("demo_count", 1, 10), ("demo_disconnect", 1, 10),
                                              ("demo_long", 60, 90), ("demo_timeout", 60, 1)):
                    specs[name] = {"argv": [sys.executable, "-I", "-c", script, name, marker, str(delay)],
                                   "timeout": timeout}
                fixture.jobs_config = root / "runner.json"
                fixture.jobs_config.write_text(json.dumps({"profiles": specs}), encoding="utf-8")
                target["jobs"] = {"command": "miao-test jobs", "profiles": specs}
            config.write_text(json.dumps({"targets": {"ssh:loopback": target}}), encoding="utf-8")
            fixture.config = config
            try:
                yield fixture
            finally:
                # Stop remaining workers even if an assertion interrupted an end-to-end test.
                db = root / "runner.jobs" / "jobs.db"
                if db.exists():
                    conn = sqlite3.connect(db, isolation_level=None)
                    conn.execute("UPDATE jobs SET cancel=1 WHERE state IN ('running','queued')")
                    for _ in range(50):
                        if not conn.execute("SELECT 1 FROM jobs WHERE state IN ('running','queued')").fetchone():
                            break
                        await asyncio.sleep(0.1)
                    conn.close()
