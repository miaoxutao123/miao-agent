"""Owner-only, single-use public research. No model calls, workspace inputs or URL following."""
import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from . import anysearch

PROFILE = Path(__file__).resolve().parents[1] / "mcp.research.json"
TOOLS = {"search": "query", "batch_search": "queries", "extract": "url"}
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")
URL = re.compile(r"https://([a-z0-9.-]+)(?:/[a-zA-Z0-9._~/-]*)?")
SENSITIVE = re.compile(r"as_sk_|sk-|gh[pousr]_|AKIA[A-Z\d]{16}|bearer |password|api[ _-]?key|"
                       r"\b(?:token|secret)\b|[a-z0-9_-]{36,}", re.I)


def server(public):
    """Accept one fixed profile. Never allow this entry point to load stdio or other servers."""
    config = json.loads(PROFILE.read_text(encoding="utf-8-sig"))
    headers = {"Authorization": anysearch.AUTH, anysearch.CLIENT_HEADER: "mcp/1.0.0"}
    target = {"type": "http", "url": anysearch.URL, "headers": headers}
    if config != {"mcpServers": {"anysearch": target | {"tools": list(TOOLS)}}}:
        raise ValueError("invalid research profile")
    if public:
        headers.pop("Authorization")
    return target


def host(url, domains):
    match = URL.fullmatch(url)
    if (match and len(url) <= 512 and match[1] in domains and not SENSITIVE.search(url)
            and not {".", ".."}.intersection(url.split("/"))):
        return match[1]


@dataclass(frozen=True)
class Plan:
    queries: tuple[str, ...]
    domains: tuple[str, ...]
    budget: int
    urls: tuple[str, ...] = ()
    check: str = ""

    def calls(self):
        if not (1 <= len(self.queries) * len(self.domains) <= 5 and len(self.urls) <= 5):
            raise ValueError("specify 1–5 query/domain pairs and at most 5 pages")
        for values in (self.queries, self.domains, self.urls):
            if type(values) is not tuple or len(values) != len(set(values)):
                raise ValueError("provide distinct values")
        for d in self.domains:
            if (not DOMAIN.fullmatch(d) or len(d) > 253 or d.split(".")[-1] in
                    {"localhost", "local", "internal", "lan", "home", "arpa", "test", "onion", "invalid", "example"}
                    or SENSITIVE.search(d)):
                raise ValueError("use explicit lowercase public host names")
        for q in self.queries:
            if (not re.fullmatch(r"[\w .+#\-\u4e00-\u9fff]{1,120}", q) or q != q.strip()
                    or not any(c.isalpha() for c in q) or SENSITIVE.search(q)):
                raise ValueError("use short public search terms only")
        if self.check and (not self.check.strip() or not self.check.isprintable() or
                           len(self.check) > 120 or SENSITIVE.search(self.check)):
            raise ValueError("use a short public phrase for comparison")
        if any(not host(url, self.domains) for url in self.urls):
            raise ValueError("use a simple HTTPS URL on an approved host without parameters")
        searches = [{"query": f"site:{d} {q}", "max_results": 3}
                    for q in self.queries for d in self.domains]
        n = len(searches)
        if type(self.budget) is not int or not n + len(self.urls) <= self.budget <= 10:
            raise ValueError("plan must fit the specified budget of 1–10 units")
        first = ("search", searches[0], 1) if n == 1 else ("batch_search", {"queries": searches}, n)
        return [first] + [("extract", {"url": url}, 1) for url in self.urls]


def links(result, domains):
    # A candidate link is evidence only. It cannot schedule an extraction.
    text = json.dumps(result, ensure_ascii=False)
    found = {}
    for url in re.findall(r'https://[^\s<>"\\()\[\]]+', text):
        url = url.rstrip(".,;:")
        if host(url, domains):
            found[url] = None
    return list(found)[:15]


def page(result, url, plan):
    if not isinstance(result, dict) or result.get("url") != url or not isinstance(result.get("content"), str):
        raise ValueError("unexpected extract response")
    text = " ".join(result["content"].split())
    if not text:
        raise ValueError("empty page")
    pattern = plan.check or plan.queries[0]
    match = re.search(re.escape(pattern), text, re.I)
    return {"url": url, "host": host(url, plan.domains), "title": str(result.get("title", ""))[:240],
            "sha256": sha256(text.encode()).hexdigest(), "preview": text[:4096],
            "truncated": len(text) > 4096,
            "excerpt": text[max(0, match.start()-100):match.end()+100] if match else None}


def compare(pages, phrase):
    # Conservatively collapse subdomains and identical page copies. This is not a truth judgement.
    sites, digests, matches = set(), set(), []
    for p in pages:
        site = ".".join(p["host"].split(".")[-2:])
        if p["excerpt"] and site not in sites and p["sha256"] not in digests:
            sites.add(site)
            digests.add(p["sha256"])
            matches.append(p["url"])
    return {"phrase": phrase, "sources": matches,
            "status": "multiple_text_matches" if len(matches) >= 2 else "insufficient_evidence"}


async def research(plan, *, approve_search=False, approve_extract=False, public=False, key=None):
    calls = plan.calls()
    if any(type(v) is not bool for v in (approve_search, approve_extract, public)):
        raise ValueError("explicit boolean grants required")
    if key and key in json.dumps([calls, plan.check], ensure_ascii=False):
        raise ValueError("credential in research plan")
    if approve_extract and not (approve_search and plan.urls):
        raise ValueError("extraction requires explicit search approval and exact URLs")
    report = {"schema": "miao.research.v1", "origin": anysearch.ORIGIN, "public": public,
              "budget": plan.budget, "spent": 0, "status": "preview", "untrusted": True,
              "calls": [{"tool": name, "arguments": args, "units": cost,
                         "status": "planned" if name != "extract" or approve_extract else "withheld"}
                        for name, args, cost in calls], "links": [], "pages": []}
    if approve_search is True:
        try:
            async with asyncio.timeout(180), AsyncExitStack() as stack:
                from mcp import ClientSession

                if not public and not key:
                    raise ValueError("authenticated research requires a credential")
                streams = await anysearch.connect(stack, server(public), key=key)
                session = await stack.enter_async_context(ClientSession(*streams))
                await session.initialize()
                tools = {item.name: item.inputSchema for item in (await session.list_tools()).tools}
                for call in report["calls"]:
                    if call["status"] == "withheld":
                        continue
                    name = call["tool"]
                    schema = tools[name]
                    if (schema.get("required") != [TOOLS[name]]
                            or not call["arguments"].keys() <= schema["properties"].keys()):
                        raise ValueError("unexpected tool schema")
                for call in report["calls"]:
                    if call["status"] == "withheld":
                        continue
                    name, args = call["tool"], call["arguments"]
                    # Debit before dispatch. A timeout or unknown result never replenishes this grant.
                    report["spent"] += call["units"]
                    call.update(status="unknown", sent_at=datetime.now(timezone.utc).isoformat())
                    reply = await asyncio.wait_for(session.call_tool(name, arguments=args), 30)
                    call["status"] = "failed"
                    if reply.isError or (key and key in reply.model_dump_json()):
                        raise ValueError("unusable tool response")
                    result = reply.structuredContent
                    if result is None:
                        result = [c.text for c in reply.content if c.type == "text"]
                    if name == "extract":
                        report["pages"].append(page(result, args["url"], plan))
                    else:
                        report["links"] = links(result, plan.domains)
                    call["status"] = "ok"
            report["status"] = "ok" if report["links"] else "no_matching_links"
        except Exception:
            # Never forward SDK errors, server text, request headers or credential values.
            report["status"] = "stopped"
    report["comparison"] = compare(report["pages"], plan.check or plan.queries[0])
    return report
