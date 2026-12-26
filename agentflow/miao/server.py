"""Loopback, one owner, one workspace, one ASGI worker."""
import argparse
import asyncio
import codecs
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from . import checkpoints, coding, contest, orchestration, quality, routing, self_management, test_profiles
from . import library_bridge, library_b5, variables, capabilities, scene_model
from .media_service import MediaService
from .recall_b8 import Recall, quick_alias
from .rc_flow import Workflows
from . import voice_b7, desktop_plan
from .vector_b6 import VectorService
from .parallel import Parallel
from .workspaces import Workspaces
from .workspace_hub import WorkspaceHub, branch_status
from .workspace_joint import JointChecks
from .watch import Watch
from .session_export import export
from .clients import Gateway, GatewayFailure, Runner
from .compact import DEFAULT_BYTES
from .dispatch import Dispatch
from .engine import Engine
from .study import Study
from .delivery import propose
from .extensions import Extensions
from .store import Conflict, Store, uid


def build_app(root, db, binary, url, project, gateway_token, daemon_token,
              context_bytes=DEFAULT_BYTES, ssh=None, mcp=None, jobs=None, skills=None, context_tokens=None,
              generations=1, review_selector=None, catalog=None):
    if min(len(gateway_token), len(daemon_token)) < 24 or gateway_token == daemon_token:
        raise ValueError("set two distinct tokens of at least 24 characters")
    if generations < 1:
        raise ValueError("at least one generation slot required")
    if urlsplit(url).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("only local gateway supported")
    if db.resolve().is_relative_to(root.resolve()) or binary.resolve().is_relative_to(root.resolve()):
        raise ValueError("state and executable must be outside the workspace")
    if any(p and p.resolve().is_relative_to(root.resolve()) for p in (ssh, mcp, jobs, skills, catalog)):
        raise ValueError("keep trusted tool configuration outside the workspace")
    if skills and root.resolve().is_relative_to(skills.resolve()):
        raise ValueError("use a separate trusted skills directory")

    @asynccontextmanager
    async def lifespan(app):
        store = Store(db, root, project)
        vault_path = os.environ.get("MIAO_VARIABLE_DB", db.resolve().parent / "variables.sqlite3")
        vault = variables.Variables(store, root, vault_path)
        extensions = Extensions(ssh, mcp, root=root.resolve(), jobs=jobs, skills=skills)
        if extensions.profiles.keys() & test_profiles.PROFILES.keys():
            raise ValueError("test profile names are reserved")
        runner = Runner(binary, root, db.resolve().parent / "jobs", extensions.profiles)
        test_profiles.configure(runner)
        gateway = Gateway(url, gateway_token, project, extensions.tools)
        try:
            if extensions.profiles:
                await runner.start()
            await extensions.reload()
            app.state.engine = Engine(store, gateway, runner, context_bytes=context_bytes,
                                      extensions=extensions, context_tokens=context_tokens,
                                      generations=generations, stream_text=True, spaces=Workspaces(store, runner),
                                      review_selector=review_selector)
            engine = app.state.engine
            engine.variables = vault
            engine.capabilities = capabilities.Catalog(store, extensions, vault)
            async def design(prompt,seed):
                return await scene_model.scene(engine,prompt,seed)
            app.state.voice = voice_b7.VoiceSession()
            app.state.media = MediaService(db.resolve().with_suffix(".media"), gateway=engine.gateway,
                                           scene_model=design if project in ("strata","gateway") else None)
            if project in ("strata","gateway"):
                engine.capabilities.media = app.state.media
            app.state.library = library_b5.Library(db.resolve().with_suffix(".library-b5.sqlite3"))
            app.state.vectors = VectorService(db.resolve().with_suffix(".vectors-b6.sqlite3"),project,
                                              app.state.library,app.state.media)
            engine.recall = Recall(store, app.state.vectors)
            app.state.workflows = Workflows(db.resolve().with_suffix(".workflows"),engine)
            app.state.study = Study(store, root)
            app.state.hub = WorkspaceHub(store, root, catalog)
            app.state.joint = JointChecks(app.state.hub, binary)
            app.state.dispatch = Dispatch(app.state.engine)
            app.state.parallel = Parallel(app.state.dispatch)
            app.state.watch = Watch(app.state.parallel)
            app.state.watch.start()
            try:
                yield
            finally:
                await app.state.workflows.close()
                await app.state.media.close()
                await app.state.watch.close()
                await app.state.dispatch.close()
                app.state.hub.observe()
                await app.state.engine.spaces.lsp.close()
        finally:
            await runner.close()
            await gateway.http.aclose()
            store.db.close()
            await extensions.close()

    async def api(req):
        if req.url.path == "/healthz":
            return JSONResponse({"alive": True})
        got = req.headers.get("authorization", "").encode()
        if "origin" in req.headers or not secrets.compare_digest(got, ("Bearer " + daemon_token).encode()):
            return JSONResponse({"error": "unauthorized"}, 401)
        engine = req.app.state.engine
        store = engine.store
        dispatch = req.app.state.dispatch
        watch = req.app.state.watch
        path = req.path_params
        rid = path.get("rid")
        async def active_jobs():
            jobs = []
            for job in store.recent_jobs():
                if job["target"] == "local" and job["receipt"] == "ok":
                    status = await engine.spaces.status(job["run_id"], job["job_id"])
                    if status.get("result", {}).get("state") == "running":
                        jobs.append(job["job_id"])
            return jobs

        async def advance(run_id, approval=None):
            task = dispatch.schedule(run_id, approval)
            if req.app.state.hub.catalog:
                task.add_done_callback(lambda _: req.app.state.hub.observe())
            if req.query_params.get("async") == "1" or req.headers.get("prefer") == "respond-async":
                return JSONResponse(store.view(run_id), 202, headers={"Location": "/v1/runs/" + run_id})
            try:
                return JSONResponse(await asyncio.shield(task))
            except asyncio.CancelledError:
                if task.cancelled() and store.run(run_id)["state"] == "cancelled":
                    return JSONResponse(store.view(run_id))
                raise

        try:
            body = bytearray()
            maximum = {"/v1/desktop/ground":9*1024*1024,"/v1/workflows":2*1024*1024,"/v1/voice":6*1024*1024,"/v1/vectors":12*1024*1024,"/v1/media":12*1024*1024,"/v1/library":44*1024*1024}.get(req.url.path,65536)
            async for chunk in req.stream():
                if len(body) + len(chunk) > maximum:
                    return JSONResponse({"error": "input_too_large"}, 413)
                body.extend(chunk)
            data = await asyncio.to_thread(json.loads,body) if len(body)>65536 else json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError()
            if req.method == "POST" and dispatch.closing:
                return JSONResponse({"error": "daemon_stopping"}, 503)
            if req.url.path == "/v1/capabilities":
                return JSONResponse(engine.capabilities.update(data) if req.method=="POST"
                                    else engine.capabilities.snapshot())
            if req.url.path == "/v1/workflows":
                return JSONResponse(await req.app.state.workflows.handle(data))
            if req.url.path == "/v1/desktop/ground":
                from .rc_ground import locate
                try:
                    return JSONResponse(await locate(engine.gateway,data))
                except (GatewayFailure,httpx.HTTPError):
                    return JSONResponse({"error":"local_vision_unavailable"},502)
            if req.url.path == "/v1/desktop/plan":
                try:
                    return JSONResponse(await desktop_plan.plan(engine.gateway,data))
                except (GatewayFailure,httpx.HTTPError):
                    return JSONResponse({"error":"local_planner_unavailable"},502)
            if req.url.path == "/v1/voice":
                try:
                    return JSONResponse(await req.app.state.voice.request(data,engine.gateway,req.app.state.media))
                except GatewayFailure as exc:
                    return JSONResponse({"error":exc.info["reason"]},502)
                except httpx.HTTPError:
                    return JSONResponse({"error":"speech_unavailable"},502)
            if req.url.path == "/v1/vectors":
                try:
                    return JSONResponse(await req.app.state.vectors.handle(data,engine))
                except (GatewayFailure,httpx.HTTPError):
                    return JSONResponse({"error":"retrieval_unavailable" if data.get("allow_cloud") is True else "local_retrieval_unavailable"},502)
            if req.url.path == "/v1/media":
                return JSONResponse(await req.app.state.media.handle(data if req.method=="POST" else {}))
            if req.url.path == "/v1/library":
                try:
                    return JSONResponse(await req.app.state.library.handle(data,engine))
                except (GatewayFailure,httpx.HTTPError):
                    return JSONResponse({"error":"local_library_unavailable"},502)
            if req.url.path.startswith("/v1/variables"):
                session = data.get("session", req.query_params.get("session", ""))
                if session and not variables.SESSION.fullmatch(session):
                    raise ValueError()
                vault = engine.variables
                if req.url.path.endswith("/inspect"):
                    return JSONResponse({"matches":vault.inspect(data["text"],session)})
                if req.url.path.endswith("/forget"):
                    return JSONResponse({"deleted":vault.forget(data["scope"],data["name"],session)})
                return JSONResponse({"items":vault.items(session)})
            if req.url.path == "/v1/library/chat":
                try:
                    async with engine.generation_lock:
                        return JSONResponse(await library_bridge.continue_chat(engine.gateway, data, variables.scrub))
                except (GatewayFailure, httpx.HTTPError):
                    return JSONResponse({"error":"local_library_unavailable"},502)
            if req.url.path == "/v1/checkpoints":
                return JSONResponse(checkpoints.recent(dispatch))
            if req.url.path == "/v1/quality":
                return JSONResponse(quality.summary(store))
            if req.url.path == "/v1/quality/contest":
                return JSONResponse(await contest.compare(engine, data["runs"], data.get("budget")))
            if req.url.path == "/v1/quality/history":
                q = req.query_params
                return JSONResponse(quality.history(store, int(q.get("limit", 30)), model=q.get("model"),
                                                    test_profile=q.get("test_profile")))
            if req.url.path == "/v1/parallel/plan":
                return JSONResponse(await req.app.state.parallel.plan(data))
            if req.url.path == "/v1/parallel/route":
                graph = orchestration.graph(data)
                test_profiles.action(graph["test_profile"])
                try:
                    catalog = await engine.gateway.info("models")
                    opts = data.get("routing")
                    dynamic = isinstance(opts, dict) and opts.get("respect_balance") is True
                    usage = await engine.gateway.info("usage") if dynamic else None
                except httpx.HTTPError:
                    return JSONResponse({"error": "gateway_unavailable"}, 502)
                runs = quality.history(store, 100, test_profile=graph["test_profile"])["runs"]
                outcomes = [{"model": r["workers"][0], "first_passed": r["first_passed"]} for r in runs
                            if len(r["workers"]) == 1 and r["first_passed"] is not None and r["tested"]
                            and r["state"] != "cancelled"]
                try:
                    return JSONResponse(routing.route(data | graph, catalog, outcomes, usage))
                except ValueError as exc:
                    return JSONResponse({"error": str(exc)}, 400)
            if req.url.path == "/v1/parallel":
                groups = req.app.state.parallel
                return JSONResponse(watch.group(await groups.create(data)) if req.method == "POST"
                                    else [watch.group(g, False) for g in groups.recent()])
            if "gid" in path:
                groups, gid = req.app.state.parallel, path["gid"]
                if req.url.path.endswith("/watch"):
                    if req.method == "POST":
                        models = None
                        if data.get("action") == "start" and data.get("autonomy") is not None:
                            try:
                                models = await engine.gateway.info("models")
                            except httpx.HTTPError:
                                return JSONResponse({"error": "gateway_unavailable"}, 502)
                        return JSONResponse(watch.command(gid, data, models))
                    if not store.db.execute("SELECT 1 FROM parallel_groups WHERE id=?", (gid,)).fetchone():
                        raise KeyError(gid)
                    return JSONResponse(watch.view(gid))
                if req.method == "POST":
                    result = await groups.command(gid, path["command"], data)
                    watch.changed.set()
                    return JSONResponse(watch.group(result) if "tasks" in result and "id" in result else result)
                if req.url.path.endswith("/diff"):
                    return JSONResponse(await groups.diff(gid))
                return JSONResponse(watch.group(groups.view(gid)))
            if req.url.path == "/v1/shutdown":
                await watch.close()
                await dispatch.close(drain=5)
                if hasattr(req.app.state, "server"):
                    req.app.state.server.should_exit = True
                return JSONResponse({"stopping": True})
            if req.url.path == "/v1/activity":
                status = {"runs": list(dispatch.tasks), "local_jobs": await active_jobs()}
                if req.app.state.workflows.running:
                    status["workflows"]=list(req.app.state.workflows.running)
                if watched := watch.active():
                    status["watches"] = [r["group_id"] for r in watched]
                return JSONResponse(status)
            if req.url.path == "/v1/model-capabilities":
                try:
                    return JSONResponse(await engine.gateway.info("capabilities"))
                except httpx.HTTPError:
                    return JSONResponse({"error":"gateway_unavailable"},502)
            if req.url.path in ("/v1/usage", "/v1/models"):
                try:
                    result = await engine.gateway.info(req.url.path.rsplit("/", 1)[1])
                    if req.url.path == "/v1/models":
                        # Desktop and terminal generation pickers must not offer encoders.
                        result = {k:v for k,v in result.items() if v.get("operation","generation")=="generation"}
                    return JSONResponse(result)
                except httpx.HTTPError:
                    return JSONResponse({"error": "gateway_unavailable"}, 502)
            if req.url.path in ("/v1/git/status", "/v1/git/diff"):
                name = "git_" + req.url.path.rsplit("/", 1)[1]
                result = await engine.runner.execute(uid(), {"name": name, "arguments": {}}, False)
                if result["status"] != "ok":
                    return JSONResponse(result, 409)
                return JSONResponse(result["result"])
            if req.url.path == "/v1/changes":
                return JSONResponse(store.changes())
            if req.url.path == "/v1/test-profiles":
                return JSONResponse(list(test_profiles.PROFILES.values()))
            if req.url.path == "/v1/recall":
                return JSONResponse(await engine.recall.handle(data,engine))
            if req.url.path == "/v1/memory":
                if req.method == "POST":
                    if str(data.get("key","")).startswith("library/") and project != "strata" and not await quick_alias(engine.gateway):
                        raise Conflict("imported memory is local only")
                    if any(variables.detect(str(data.get(k,""))) for k in ("key","text")):
                        raise Conflict("secret_in_memory")
                    return JSONResponse(await store.memory.save(data))
                q = req.query_params
                if "q" in q:
                    return JSONResponse(await store.memory.search(q["q"], int(q.get("limit", 8)), q.get("focus")))
                return JSONResponse(await store.memory.list(int(q.get("limit", 100)), int(q.get("offset", 0))))
            if req.url.path == "/v1/memory/search":
                try:
                    return JSONResponse(await engine.search_memory(data["q"], data.get("limit", 4)))
                except GatewayFailure:
                    return JSONResponse({"error": "gateway_unavailable"}, 502)
            if req.url.path == "/v1/memory/forget":
                return JSONResponse(store.memory.forget(data))
            if req.url.path == "/v1/project/propose":
                try:
                    return JSONResponse(await propose(engine, req.app.state.study.learning, data))
                except GatewayFailure as exc:
                    return JSONResponse({"error":"gateway_unavailable", **exc.info}, 502)
                except httpx.HTTPError:
                    return JSONResponse({"error":"gateway_unavailable"}, 502)
            if req.url.path in {"/v1/project/study", "/v1/project/recursive", "/v1/project/advance",
                                "/v1/project/semantic", "/v1/project/delivery", "/v1/project/learning"}:
                action = req.url.path.rsplit("/", 1)[1]
                return JSONResponse(await req.app.state.study.request(action, data))
            if req.url.path == "/v1/project/plan":
                from .repo_plan import plan
                selected_root = engine.spaces.root(req.query_params.get("run_id"))
                return JSONResponse(await asyncio.to_thread(plan, selected_root))
            if req.url.path.startswith("/v1/project/"):
                q = req.query_params
                return JSONResponse(await engine.spaces.query(q.get("run_id"), req.url.path.rsplit("/", 1)[1],
                                                              q.get("q", ""), q.get("path", ""),
                                                              int(q.get("line", 1)), int(q.get("column", 1))))
            if req.url.path == "/v1/tests" or "change_id" in path:
                profile = "python_unittest"
                if "change_id" in path:
                    action = coding.undo(store, path["change_id"])
                    text = "撤销变更 " + path["change_id"]
                else:
                    profile = data.get("profile", profile)
                    action = test_profiles.action(profile)
                    text = "运行 " + test_profiles.PROFILES[profile]["label"]
                run_id, _ = store.create("local_" + uid()[:12], uid(), text, "local", "code",
                                         action=action, test_profile=profile)
                return await advance(run_id)
            if "session" in path and req.url.path.endswith("/export"):
                return JSONResponse(export(store, path["session"], req.query_params.get("format", "markdown")))
            if req.url.path == "/v1/workspace/joint":
                return JSONResponse(await req.app.state.joint.handle(data))
            if req.url.path == "/v1/workspace/hub":
                if req.method == "POST":
                    if data.get("action") == "branch" and (await active_jobs() or dispatch.tasks or watch.active()):
                        raise Conflict("请先结束运行中的任务、作业或值守")
                    if data.get("action") == "worktree":
                        await asyncio.to_thread(req.app.state.hub.change, data)
                    else:
                        req.app.state.hub.change(data)
                hub = req.app.state.hub
                pin = hub.dependency()
                status, upstream = await asyncio.gather(asyncio.to_thread(branch_status, root),
                                                        asyncio.to_thread(hub.dependency_status, pin))
                return JSONResponse(hub.view(git_status=status, upstream=(pin, upstream)))
            if req.url.path == "/v1/workspace":
                return JSONResponse({"project": project, "workspace": str(root.resolve()),
                                     "demo": project=="demo" or bool(os.getenv("MIAO_DEMO_REASON")),
                                     "demo_reason": os.getenv("MIAO_DEMO_REASON"),
                                     "run_snapshot": True,
                                     "run_counts": store.workspace_counts(),
                                     "preferences": req.app.state.hub.preferences(),
                                     "code_tools": len(coding.CODE_TOOLS),
                                     "language_services": engine.spaces.lsp.status(),
                                     "tools": len(engine.extensions.tools), "skills": len(engine.extensions.skills)})
            if req.url.path == "/v1/sessions" or ("session" in path and req.url.path.endswith("/runs")):
                limit = int(req.query_params.get("limit", 50))
                offset = int(req.query_params.get("offset", 0))
                if not 1 <= limit <= 200 or not 0 <= offset < 2**63:
                    raise ValueError()
                if "session" in path:
                    return JSONResponse(store.history(path["session"], limit, offset,
                                                      req.query_params.get("message_id")))
                return JSONResponse(store.sessions(limit, offset))
            if req.url.path == "/v1/tools":
                return JSONResponse([*coding.CODE_TOOLS, *engine.extensions.searches()] if req.query_params.get("mode") in ("code", "isolated")
                                    else engine.capabilities.tools(None,engine.extensions.tools))
            if req.url.path == "/v1/skills":
                return JSONResponse([item[0] for item in engine.extensions.skills.values()])
            if req.url.path == "/v1/mcp/reload":
                try:
                    return JSONResponse(await engine.extensions.reload())
                except ValueError:
                    return JSONResponse({"error": "mcp_discovery_failed"}, 502)
            if req.url.path == "/v1/jobs":
                return JSONResponse(store.recent_jobs())
            if "job" in path:
                job_id = path["job"]
                job = store.job(job_id)
                if not job:
                    return JSONResponse({"error": "job_not_found"}, 404)
                remote = job["name"] == "ssh_job_start"
                if req.url.path.endswith("/logs"):
                    if remote:
                        return JSONResponse({"error": "remote_tail_only"}, 400)
                    stream = req.query_params.get("stream", "stdout")
                    offset = int(req.query_params.get("offset", 0))
                    if stream not in ("stdout", "stderr") or not 0 <= offset < 2**63:
                        raise ValueError()
                    log = engine.spaces.jobs(job["run_id"]) / job_id / (stream + ".log")
                    if not log.is_file():
                        return JSONResponse({"error": "log_not_found"}, 404)
                    with log.open("rb") as f:
                        f.seek(offset)
                        chunk = f.read(32768)
                        text, used = codecs.utf_8_decode(chunk, "replace", len(chunk) < 32768)
                        return JSONResponse({"stream": stream, "offset": offset, "next_offset": offset + used,
                                             "text": text})
                if remote:
                    ssh = engine.extensions.ssh
                    args = {"target": job["arguments"]["target"], "job_id": job_id}
                    if error := engine.remote_job_error(args, job):
                        raise Conflict(error)
                    result = await ssh.execute_job(uid(), "ssh_job_status", args, False)
                else:
                    result = await engine.spaces.status(job["run_id"], job_id)
                if result["status"] == "failed":
                    return JSONResponse(result, 404 if result.get("error") == "job_not_found" else 502)
                return JSONResponse(result["result"])
            if "session" in path:
                if req.url.path.endswith("/compact"):
                    return JSONResponse(engine.compact(path["session"]))
                mid, text = data["message_id"], data["text"]
                mode = data.get("mode", "single")
                is_code = mode in ("code", "isolated")
                profile = data.get("test_profile", "python_unittest") if is_code else "python_unittest"
                if is_code:
                    test_profiles.action(profile)
                repair = data.get("python_repair", False)
                manage = data.get("self_manage", False)
                local = repair or manage or self_management.parent_run(path["session"])
                selector = data.get("role_or_model", "model:qwen4" if local else "role:code" if is_code else "role:main")
                # Pin the user-selected default just like an explicit model so
                # text-only connections never receive the agent tool catalog.
                if mode == "single" and not local and selector == "role:main" and project == "gateway":
                    if alias := os.getenv("MIAO_QUICK_MODEL"):
                        selector = "model:" + alias
                if not all(isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", v)
                           for v in (path["session"], mid)):
                    raise ValueError()
                if not isinstance(text, str) or not text.strip() or not isinstance(selector, str):
                    raise ValueError()
                approval_model = data.get("approval_model")
                if approval_model is not None and (project != "cloud" or data.get("synthetic") is not True):
                    raise ValueError("cloud approval requires an explicitly synthetic cloud project")
                text, save = engine.variables.prepare(path["session"], text, data.get("secret_choices"),
                                                      data.get("direct_confirmed",False))
                rid, fresh = store.create(path["session"], mid, text, selector, mode, test_profile=profile,
                                          save_secrets=save,
                                          approval_model=approval_model, approval_route=data.get("approval_route"),
                                          resolve_dependency=req.app.state.hub.verify_dependency if is_code else None,
                                          approval_mode=data.get("approval_mode", "manual"),
                                          approval_paths=data.get("approval_paths"),
                                          team_models=data.get("team_models"),
                                          review_models={k: data[k] for k in ("review_model", "audit_model") if k in data} or None,
                                          engineering=data.get("engineering", False), python_repair=repair, self_manage=manage,
                                          project_instructions=req.app.state.hub.instructions() if mode != "team" else "",
                                          depends_on=data.get("depends_on"), max_reworks=data.get("max_reworks"))
                return await advance(rid) if fresh else JSONResponse(store.view(rid))
            store.run(rid)
            if req.url.path.endswith("/checkpoints"):
                return JSONResponse(checkpoints.detail(dispatch, rid))
            if req.url.path.endswith("/recovery"):
                return JSONResponse(await engine.spaces.reconcile(rid))
            if req.url.path.endswith("/isolation"):
                return JSONResponse(await engine.spaces.preview(rid))
            if req.url.path.endswith("/publish"):
                return await advance(await engine.spaces.owner_action(rid, discard=False))
            if req.url.path.endswith("/discard"):
                return JSONResponse(await engine.spaces.owner_action(rid, discard=True))
            if req.url.path.endswith("/pause"):
                view = store.pause(rid, data.get("after_step"))
                if view["pause_requested"]:
                    engine.interrupt_judge(rid)
                return JSONResponse(view)
            if req.url.path.endswith("/auto/stop"):
                view = store.stop_auto(rid)
                engine.interrupt_judge(rid)
                return JSONResponse(view)
            if "op" in path:
                if type(data["allow"]) is not bool:
                    raise ValueError()
                # A pending ticket is visible while the previous worker closes its runner.
                # Wait for that owner to exit. Dispatch still decides concurrent votes atomically.
                closing = dispatch.tasks.get(rid)
                if closing and store.run(rid)["state"] == "waiting":
                    await asyncio.wait([closing])
                if data["allow"] and rid in store.reopened:
                    await checkpoints.prepare(dispatch, rid, approval=True)
                return await advance(rid, (path["op"], data["fingerprint"], data["allow"]))
            if req.url.path.endswith("/stream"):
                after = int(req.headers.get("last-event-id") or req.query_params.get("after", "0"))
                if not 0 <= after < 2**63:
                    raise ValueError()
                return StreamingResponse(dispatch.stream(rid, after), media_type="text/event-stream",
                                         headers={"Cache-Control": "no-store"})
            if req.url.path.endswith("/events"):
                after = int(req.query_params.get("after", 0))
                if not 0 <= after < 2**63:
                    raise ValueError()
                if req.query_params.get("snapshot")=="1":
                    # The single ASGI worker cannot advance this run between these two reads.
                    return JSONResponse({"run":store.view(rid),"events":store.events(rid,after)})
                return JSONResponse(store.events(rid, after))
            if req.url.path.endswith("/cancel"):
                result = dispatch.cancel(rid)
                if rid not in dispatch.tasks:
                    req.app.state.parallel.finished(rid)
                return JSONResponse(result)
            if req.url.path.endswith("/resume"):
                await dispatch.prepare_resume(rid, data.get("checkpoint_seq"), data.get("verify_receipt", False))
                return await advance(rid)
            if req.url.path.endswith("/close"):
                if rid in dispatch.tasks:
                    raise Conflict("run is active")
                closed = store.close_unknown(rid, data["note"])
                req.app.state.parallel.finished(rid)
                return JSONResponse(closed)
            return JSONResponse(store.view(rid))
        except Conflict as exc:
            return JSONResponse({"error": str(exc)}, 409)
        except (KeyError, ValueError, TypeError):
            return JSONResponse({"error": "invalid input or unknown id"}, 400)

    return Starlette(lifespan=lifespan, routes=[
        Route("/healthz", api),
        Route("/v1/workspace", api),
        Route("/v1/workspace/hub", api, methods=["GET", "POST"]),
        Route("/v1/workspace/joint", api, methods=["POST"]),
        Route("/v1/quality", api),
        Route("/v1/quality/contest", api, methods=["POST"]),
        Route("/v1/checkpoints", api),
        Route("/v1/runs/{rid}/checkpoints", api),
        Route("/v1/quality/history", api),
        Route("/v1/parallel", api, methods=["GET", "POST"]),
        Route("/v1/parallel/plan", api, methods=["POST"]),
        Route("/v1/parallel/route", api, methods=["POST"]),
        Route("/v1/parallel/{gid}", api),
        Route("/v1/parallel/{gid}/diff", api),
        Route("/v1/parallel/{gid}/watch", api, methods=["GET", "POST"]),
        Route("/v1/parallel/{gid}/{command}", api, methods=["POST"]),
        Route("/v1/activity", api),
        Route("/v1/shutdown", api, methods=["POST"]),
        Route("/v1/models", api),
        Route("/v1/model-capabilities", api),
        Route("/v1/usage", api),
        Route("/v1/git/status", api),
        Route("/v1/git/diff", api),
        Route("/v1/changes", api),
        Route("/v1/changes/{change_id}/rollback", api, methods=["POST"]),
        Route("/v1/tests", api, methods=["POST"]),
        Route("/v1/test-profiles", api),
        Route("/v1/capabilities", api, methods=["GET","POST"]),
        Route("/v1/library", api, methods=["POST"]),
        Route("/v1/workflows",api,methods=["POST"]),
        Route("/v1/desktop/ground",api,methods=["POST"]),
        Route("/v1/desktop/plan",api,methods=["POST"]),
        Route("/v1/voice",api,methods=["POST"]),
        Route("/v1/vectors",api,methods=["POST"]),
        Route("/v1/media", api, methods=["GET","POST"]),
        Route("/v1/variables", api),
        Route("/v1/variables/inspect", api, methods=["POST"]),
        Route("/v1/variables/forget", api, methods=["POST"]),
        Route("/v1/library/chat", api, methods=["POST"]),
        Route("/v1/recall", api, methods=["POST"]),
        Route("/v1/memory", api, methods=["GET", "POST"]),
        Route("/v1/memory/search", api, methods=["POST"]),
        Route("/v1/memory/forget", api, methods=["POST"]),
        Route("/v1/project/plan", api),
        Route("/v1/project/study", api),
        Route("/v1/project/propose", api, methods=["POST"]),
        Route("/v1/project/delivery", api, methods=["POST"]),
        Route("/v1/project/learning", api),
        Route("/v1/project/recursive", api, methods=["POST"]),
        Route("/v1/project/advance", api, methods=["POST"]),
        Route("/v1/project/semantic", api, methods=["POST"]),
        Route("/v1/project/index", api),
        Route("/v1/project/tree", api),
        Route("/v1/project/file", api),
        Route("/v1/project/symbols", api),
        Route("/v1/project/context", api),
        Route("/v1/project/lsp", api),
        Route("/v1/sessions/{session}/export", api),
        Route("/v1/sessions", api),
        Route("/v1/sessions/{session}/runs", api),
        Route("/v1/tools", api),
        Route("/v1/skills", api),
        Route("/v1/mcp/reload", api, methods=["POST"]),
        Route("/v1/jobs", api),
        Route("/v1/jobs/{job}", api),
        Route("/v1/jobs/{job}/logs", api),
        Route("/v1/sessions/{session}/compact", api, methods=["POST"]),
        Route("/v1/sessions/{session}/messages", api, methods=["POST"]),
        Route("/v1/runs/{rid}", api),
        Route("/v1/runs/{rid}/recovery", api),
        Route("/v1/runs/{rid}/events", api),
        Route("/v1/runs/{rid}/stream", api),
        Route("/v1/runs/{rid}/resume", api, methods=["POST"]),
        Route("/v1/runs/{rid}/isolation", api),
        Route("/v1/runs/{rid}/pause", api, methods=["POST"]),
        Route("/v1/runs/{rid}/auto/stop", api, methods=["POST"]),
        Route("/v1/runs/{rid}/publish", api, methods=["POST"]),
        Route("/v1/runs/{rid}/discard", api, methods=["POST"]),
        Route("/v1/runs/{rid}/cancel", api, methods=["POST"]),
        Route("/v1/runs/{rid}/close", api, methods=["POST"]),
        Route("/v1/runs/{rid}/approvals/{op}", api, methods=["POST"]),
    ])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--workspace-catalog", type=Path)
    parser.add_argument("--runner", required=True, type=Path)
    parser.add_argument("--gateway", default="http://127.0.0.1:8721")
    parser.add_argument("--port", type=int, default=8722)
    parser.add_argument("--project", default="demo")
    parser.add_argument("--context-bytes", type=int, default=DEFAULT_BYTES)
    parser.add_argument("--context-tokens", type=int)
    parser.add_argument("--generations", type=int, default=1)
    parser.add_argument("--review-selector")
    parser.add_argument("--jobs", type=Path)
    parser.add_argument("--skills", type=Path)
    parser.add_argument("--ssh", type=Path)
    parser.add_argument("--mcp", type=Path)
    args = parser.parse_args()
    app = build_app(args.workspace, args.db, args.runner, args.gateway, args.project,
                    os.environ["MIAO_GATEWAY_TOKEN"], os.environ["MIAO_DAEMON_TOKEN"],
                    args.context_bytes, args.ssh, args.mcp, args.jobs, args.skills, args.context_tokens,
                    args.generations, args.review_selector, args.workspace_catalog)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning",
                                          access_log=False, timeout_graceful_shutdown=5))
    app.state.server = server
    server.run()


if __name__ == "__main__":
    main()
