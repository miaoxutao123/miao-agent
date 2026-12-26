"""Exercise approved project-source regressions in private repositories. Offline by default."""
import argparse
import asyncio
from contextlib import suppress
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
from time import perf_counter

if __name__ == "__main__":
    # These fixtures have no external dependencies or owner-selected language servers.
    for variable in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        with suppress(KeyError):
            del os.environ[variable]

from engineering_cases import CASES, INSTRUCTIONS, ROOT
from quality_check import (BINARY, Mismatch, SCHEMA, approve, evidence, git, ledger, quality, require,
                           service, test_profiles, verify_edit)
from miao.clients import Runner
from miao.isolation import link


def write_tree(root, tree):
    for path, text in tree.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8", "surrogateescape"))


def verify_tree(root, expected):
    """Compare the entire disposable worktree. Do not traverse .git or follow links."""
    require(root.resolve() == root and not link(root), "invalid_workspace")
    found = set()
    directories = {parent.as_posix() for p in map(Path, expected) for parent in p.parents}
    def visit(folder):
        for path in folder.iterdir():
            if folder == root and path.name == ".git":
                continue
            name = path.relative_to(root).as_posix()
            require(not link(path), "unexpected_link")
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                require(name in directories, "unexpected_directory")
                visit(path)
            else:
                require(name in expected and stat.S_ISREG(info.st_mode)
                        and path.read_bytes() == expected[name].encode("utf-8", "surrogateescape"), "unexpected_content")
                found.add(name)
    visit(root)
    require(found == set(expected), "missing_files")


def explain_mismatch(choices, proposal):
    """Show one differing line pair from the nearest approved file, only on the operator's console."""
    actual = proposal.splitlines(keepends=True)
    match = max((SequenceMatcher(None, source.splitlines(keepends=True), actual) for source in choices),
                key=lambda m: m.ratio())
    _, i, end_i, j, end_j = next(op for op in match.get_opcodes() if op[0] != "equal")
    expected, proposed = match.a[i] if i < end_i else "", actual[j] if j < end_j else ""
    offset = max(0, len(os.path.commonprefix((expected, proposed))) - 25)
    for label, line, text in (("expected", i+1, expected), ("proposed", j+1, proposed)):
        print(f"{label} L{line} {ascii(text[offset:offset+140])}"[:140], flush=True)


def select(case, body, *, diagnostic=None, explain=False, extra_images=None, policy=None):
    """Never execute model bytes. Match each complete result to a reviewed local image."""
    seed = case.seed()
    require(body.get("name") == "edit_files" and not body.get("binding"), "unexpected_action")
    edits = body["arguments"]["edits"]
    if diagnostic is not None:
        diagnostic["proposed_targets"] = sorted({e["path"] for e in edits} & case.faults.keys())
        diagnostic["other_edits"] = sum(e["path"] not in case.faults for e in edits)
        diagnostic["edit_count"] = len(edits)
    if explain:
        names = {e["path"] for e in edits}
        missing = sorted(set(case.faults) - names)
        if missing:
            print("missing expected edit", ", ".join(missing), flush=True)
    require(len(edits) == len(case.faults) and {e["path"] for e in edits} == set(case.faults), "wrong_file_set")
    selected, variants = seed.copy(), {}
    for edit in edits:
        path, old = edit["path"], edit["old"]
        text = seed[path]
        if diagnostic is not None:
            diagnostic["failed_path"] = path
        if not old or text.find(old) == -1 or text.find(old) != text.rfind(old):
            status = "empty" if not old else "not_found" if old not in text else "multiple"
            if diagnostic is not None:
                diagnostic["match_failure"] = status
            if explain:
                print("old text match", path, status, flush=True)
            raise Mismatch("ambiguous_match")
        require(edit["expected_sha256"] == sha256(text.encode()).hexdigest(), "stale_version")
        proposal = text.replace(old, edit["new"], 1)
        choices = case.images(path)[1:] + (extra_images or {}).get(path, [])
        if policy is not None:
            image, evidence = policy.match(path, proposal)
            if diagnostic is not None:
                diagnostic.setdefault("equivalence", {})[path] = evidence
            if image is not None and image not in choices:
                choices.append(image)
            if image is None:
                choices = [text for text in choices if text != proposal]
        if proposal not in choices:
            if diagnostic is not None:
                diagnostic.setdefault("rejected_images", {})[path] = sha256(proposal.encode()).hexdigest()
            # Keep proposal bytes and excerpts out of the persisted diagnostic.
            left, right = text.split(case.faults[path].broken)
            scoped = proposal.startswith(left) and proposal.endswith(right)
            if diagnostic is not None:
                diagnostic["within_scope"] = scoped
            if scoped and explain:
                expr = proposal[len(left):len(proposal)-len(right)]
                print(("unrecognized expression " + ascii(expr[:140]))[:140], flush=True)
            elif explain:
                explain_mismatch(choices, proposal)
        require(proposal in choices, "unapproved_variant")
        variants[path] = choices.index(proposal)
        selected[path] = choices[variants[path]]
    verify_edit(body, seed, selected)
    if diagnostic is not None:
        diagnostic.pop("failed_path", None)
    return selected, variants


async def probe(runner, case, tree, job):
    """Use the same fixed toolchain with separate hidden tests, never the model's tests."""
    checked = case.probe(tree)
    write_tree(runner.root, checked)
    verify_tree(runner.root, checked)
    call = test_profiles.action(case.profile)
    async with asyncio.timeout(140):
        reply = await runner.execute(job, call, True)
        while reply.get("result", {}).get("state") == "running":
            await asyncio.sleep(.12)
            reply = await runner.execute("inspect", {"name": "bg_status", "arguments": {"job_id": job}}, False)
    verify_tree(runner.root, checked)
    require(reply["status"] == "ok", "probe_not_started")
    item = reply["result"]
    output = item["stdout_tail"] + item["stderr_tail"]
    tags = sorted(f.tag for f in case.faults.values() if "PROBE_" + f.tag in output)
    counts = {"pytest": pytest_summary(output)} if case.profile == "pytest" else {}
    return {"passed": quality.passed(item) and not test_profiles.no_tests(case.profile, item), **counts,
            "state": item["state"], "exit_code": item["exit_code"], "triggered": tags, "elapsed_ms": item["elapsed_ms"]}


def pytest_summary(output):
    """Bounded pytest tails keep counts and test IDs, never assertion contents."""
    counts = {key: int(n) for n, key in re.findall(r"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)\b", output)}
    syntax = ("SyntaxError: Generator expression must be parenthesized" in output
              and 'toml/encoder.py", line 176' in output.replace("\\", "/"))
    return {"collected": sum(counts.get(k, 0) for k in ("passed", "failed", "skipped", "xfailed", "xpassed")),
            "skipped": counts.get("skipped", 0), "errors": counts.get("errors", counts.get("error", 0)),
            "encoder_syntax": syntax,
            "xfailed": counts.get("xfailed", 0), "xpassed": counts.get("xpassed", 0),
            "failed": counts.get("failed", 0),
            "failures": sorted(re.findall(r"^FAILED ([\w./:-]+)", output, re.M))}


def explain_review(key, events):
    """Operator-only diagnostics. Do not attach the review body to published reports."""
    def excerpt(text):
        line = " ".join(c for c in text.split() if c.isprintable())
        line = re.sub(r"(?<!\w)(?:[A-Za-z]:\\|/)[^\s]+|[A-Za-z0-9_-]{24,}", "[已隐藏]", line)
        return line[:320]
    for event in events:
        if event["kind"] == "review":
            review = event["body"]
            print(f"[{key}] {review['verdict']} {excerpt(review['summary'])}", flush=True)
            for f in review["findings"]:
                print(f"[{key}] {excerpt(f['path'])}:{f['line']} {excerpt(f['message'])}", flush=True)


async def verify_fixture(sample, case, runner):
    sample["phase"] = "reference"
    sample["reference"] = await probe(runner, case, case.originals, "reference")
    require(sample["reference"]["passed"], "reference_failed")
    sample["phase"] = "seed"
    sample["seed"] = await probe(runner, case, case.seed(), "seed")
    expected = sorted(f.tag for f in case.faults.values())
    require(sample["seed"]["state"] == "failed" and sample["seed"]["triggered"] == expected,
            "missing_failure_signature")


async def evaluate(sample, case, base, runner, live, explain, contest=None, policy=None, script=None, prepared=None):
    seed = case.seed()
    if contest is None:
        await verify_fixture(sample, case, runner)
    sample["phase"] = "agent"
    repo = base / "repo"
    repo.mkdir()
    git(repo, "init", "--template=", "-q")
    write_tree(repo, seed)
    if getattr(case, "tracked_snapshot", False):
        git(repo, "add", "--force", "--", ".")
    verify_tree(repo, seed)
    context = prepared(base, case, sample) if prepared else service(
        base, contest.replay(case) if contest and not live else script or case, live,
        budget=contest.budget if contest else None)
    async with context as session:
        if prepared:
            api, run = session
        else:
            api = session
            run = await api("sessions/engineering/messages", {"mode": "isolated", "message_id": "seed",
                            "text": case.prompt + INSTRUCTIONS, "test_profile": case.profile, "max_reworks": 0,
                            "engineering": getattr(case, "engineering", False)})
        path = "runs/" + run["id"]
        try:
            work = base / "isolations" / run["id"] / "work"
            require(run.get("isolation") and Path(run["isolation"]["workspace"]) == work, "isolation_unavailable")
            require(run["state"] == "waiting", "no_proposal")
            sample["phase"] = "approval"
            verify_tree(work, seed)
            if contest is not None:
                contest.note(sample, run["pending"]["body"])
            candidate, sample["variants"] = select(case, run["pending"]["body"], diagnostic=sample,
                                                  explain=explain, extra_images=contest.extra if contest else None, policy=policy)
            if contest is None:
                sample["phase"] = "candidate"
                if policy is None:
                    sample["probe"] = await probe(runner, case, candidate, "candidate")
                else:
                    require(policy.profile == case.profile, "profile_changed")
                    sample["probe"], sample["isolated"] = await policy.verify(
                        candidate, BINARY, lambda worker, image: probe(worker, case, image, "candidate"))
                require(sample["probe"]["passed"], "candidate_failed")
            elif not contest.reserve(sample, candidate):
                # Identical allowlisted bytes already entered this round. Do not approve again.
                sample["phase"] = "duplicate"
                return
            verify_tree(work, seed)
            sample["phase"] = "edit"
            run = await approve(api, run)
            verify_tree(work, candidate)
            sample["candidates"].append({"oracle_ok": True if contest is None else None,
                                         "verdict": None, "checks": [], "full_passed": False})
            sample["phase"] = "test"
            require(run["state"] == "waiting", "missing_test")
            body = run["pending"]["body"]
            operation = {k: v for k, v in body.items() if k != "id"}
            allowed = getattr(case, "allowed_targets", ())
            if allowed and operation != test_profiles.action(case.profile):
                selected = next((name for name in allowed if name in candidate and name not in case.faults
                                 and operation == test_profiles.targeted(case.profile, [name])), None)
                require(selected is not None, "unexpected_command")
                sample["targeted"] = selected
                verify_tree(work, candidate)
                run = await approve(api, run)
                verify_tree(work, candidate)
                require(run["state"] == "waiting", "missing_full_suite")
                operation = {k: v for k, v in run["pending"]["body"].items() if k != "id"}
            require(operation == test_profiles.action(case.profile),
                    "unexpected_command")
            verify_tree(work, candidate)
            run = await approve(api, run)
            verify_tree(work, candidate)
        finally:
            sample["state"] = run["state"]
            events = await api(path + "/events")
            states = [e["body"] for e in events if e["kind"] == "state"]
            if states:
                sample["state"] = states[-1]
            if any(e["kind"] == "review_context" for e in events):
                sample["phase"] = "review"
            if explain:
                explain_review(sample["id"], events)
            evidence(sample, events, case)
            if case.profile in ("pytest", "python_unittest"):
                for e in events:
                    result = e["body"]
                    if e["kind"] != "test_result" or result.get("scope") != "full":
                        continue
                    log = result.get("stdout_tail", "") + result.get("stderr_tail", "")
                    if case.profile == "pytest":
                        sample["project_tests"] = pytest_summary(log)
                        continue
                    count = re.search(r"Ran (\d+) tests? in |(\d+) passed", log)
                    skip = re.search(r"(\d+) skipped|skipped=(\d+)", log)
                    if count:
                        skipped = int(skip[1] or skip[2]) if skip else 0
                        sample["project_tests"] = {"collected": int(count[1]) if count[1] else int(count[2]) + skipped,
                                                   "skipped": skipped}
            sample["read_files"] = sorted({e["body"]["path"] for e in events
                                           if e["kind"] == "read_version" and e["body"]["path"] in seed})
            sample["lookup_calls"] = dict(Counter(e["body"]["name"] for e in events if e["kind"] == "dispatched"
                and e["body"]["name"] in ("read_file", "list_files", "search", "search_text", "project_context", "symbol_lookup")))
            if case.profile == "go":
                for e in events:
                    if e["kind"] == "test_result" and e["body"].get("scope") == "full":
                        output = e["body"].get("stdout_tail", "")
                        sample["project_tests"] = {"passed_packages": len(re.findall(r"^ok\s+\S+", output, re.M))}
            if live:
                ledger(sample, await api("usage"))
            verify_tree(repo, seed)
    row, = sample["candidates"]
    expected = ["targeted", "full"] if "targeted" in sample else ["full"]
    require(row["full_passed"] and [c["scope"] for c in row["checks"]] == expected
            and all(c["passed"] for c in row["checks"]), "public_tests_failed")
    sample["phase"] = "review"
    require(run["state"] == "completed" and not run["published"], "unexpected_state")
    if getattr(case, "engineering", False):
        sample["engineering"] = run["engineering"]
        require(run["engineering"]["state"] == "passed" and run["engineering"]["full_passed"], "engineering_gate")
    require(row["verdict"] == "pass", "review_rejected")
    sample.update(phase="complete", ok=True)


async def one(key, case, live, explain=False, *, contest=None, probe_cache=None, policy=None, script=None, prepared=None):
    start = perf_counter()
    sample = {"id": key, "title": case.title, "category": "fix", "profile": case.profile,
              "origins": case.origins, "expected_candidates": 1, "approval_mismatch": False,
              "targets": [{"path": p, "line": case.seed()[p].split(f.broken)[0].count("\n") + 1,
                           "tag": f.tag} for p, f in case.faults.items()],
              "candidates": [], "phase": "prepare", "usage": quality.meter([]), "ok": False}
    try:
        require(test_profiles.PROFILES[case.profile]["available"], "profile_unavailable")
        # Cargo nests test executables under the private build tree on Windows.
        parent = None
        if (case.profile == "cargo" or len(case.originals) > 200) and os.name == "nt" and len(tempfile.gettempdir()) > 80:
            parent = ROOT / ".runtime"
            require(not link(parent), "invalid_work_directory")
            parent.mkdir(exist_ok=True)
            parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="e-", dir=parent) as tmp:
            base = Path(tmp).resolve()
            work = base / "private" / "probe"
            work.mkdir(parents=True)
            runner = Runner(BINARY, work, work.parent / "jobs")
            test_profiles.configure(runner)
            if probe_cache:
                # Only reviewed private test images share a temporary compiler cache.
                # Public project runs and hidden test results remain independent.
                runner.config["test_profiles"]["go"]["env"].update(GOCACHE=str(probe_cache), GOFLAGS="-count=1")
            try:
                await evaluate(sample, case, base, runner, live, explain, contest, policy, script, prepared)
            finally:
                await runner.close()
    except Mismatch as exc:
        sample.update(error=str(exc), approval_mismatch=sample["phase"] == "approval" or str(exc) == "unexpected_command")
    except Exception as exc:
        # Logs, file contents and provider responses never leave the temporary directory.
        sample.update(error=type(exc).__name__, ok=False)
        if isinstance(exc, RuntimeError) and exc.args and isinstance(exc.args[0], tuple):
            fields = exc.args[0]
            if len(fields) >= 2 and type(fields[1]) is int:
                sample["error"] = "http_" + str(fields[1])
    sample["elapsed_s"] = round(perf_counter() - start, 4)
    print(key, sample["phase"], sample.get("error", "PASS" if sample["ok"] else "SKIP"), sample["elapsed_s"], "s", flush=True)
    return sample


def identity(items, live):
    fixtures = json.dumps([INSTRUCTIONS, [(k, asdict(c)) for k, c in items]], sort_keys=True).encode()
    return {"schema": SCHEMA, "kind": "engineering.v1", "mode": "strata" if live else "offline",
            "suite": sha256(fixtures).hexdigest()}


async def run(items, live, explain=False):
    samples = [await one(key, case, live, explain) for key, case in items]
    metrics = quality.score(samples)
    metrics.update(reference_passed=sum(bool(s.get("reference", {}).get("passed")) for s in samples),
                   planted=sum(len(s["targets"]) for s in samples),
                   detected=sum(len(s.get("seed", {}).get("triggered", [])) for s in samples),
                   equivalent=sum(bool(s["candidates"]) and any(s["variants"].values()) for s in samples))
    metrics["seed_coverage"] = quality.ratio(metrics["detected"], metrics["planted"])
    return identity(items, live) | {"created_at": datetime.now(timezone.utc).isoformat(),
                                    "metrics": metrics, "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true", help="print short review excerpts to the local console only")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--max-drop", type=float, default=0)
    parser.add_argument("--max-growth", type=float)
    args = parser.parse_args()
    if not __debug__ or not BINARY.is_file():
        parser.error("build miao-tools and use a non-optimized interpreter")
    if (args.repeat < 1 or not 0 <= args.max_drop <= 1 or args.max_growth is not None
            and (not math.isfinite(args.max_growth) or args.max_growth < 0)):
        parser.error("expected positive repeat, 0..1 max-drop and nonnegative max-growth")
    outputs = [p.resolve() for p in (args.output, args.html, args.compare) if p]
    if len(outputs) != len(set(outputs)):
        parser.error("use separate paths for reports and baseline")
    if args.output and args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use .json for --output and .html for --html")
    prior = None
    try:
        items = [(key, CASES[key]()) for key in (args.case or CASES)] * args.repeat
        if args.compare:
            prior = json.loads(args.compare.read_text(encoding="utf-8"))
            if any(prior.get(k) != v for k, v in identity(items, args.strata).items()):
                parser.error("mismatched cases, source, mode or repetitions")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = asyncio.run(run(items, args.strata, args.explain))
    if prior is not None:
        report["comparison"] = quality.compare(report, prior, max_drop=args.max_drop, max_growth=args.max_growth)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.html:
        from engineering_report import render
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render(report, prior), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "samples" or not args.output}, ensure_ascii=False))
    if report["metrics"]["passed"] != len(items) or report.get("comparison", {}).get("violations"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
