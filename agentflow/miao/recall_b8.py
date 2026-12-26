"""Project-local, opt-in memory. Candidates never have authority to change a fact."""
import asyncio
from hashlib import sha256
import json
import re
import sqlite3
import time
import unicodedata

import httpx

from . import local_model, recall_history as versions
from . import recall_rc as rc
from .clients import GatewayFailure, encode
from .compact import excerpt
from .project_memory import _terms
from .store import Conflict, uid
from .variables import detect

DDL = """
CREATE TABLE IF NOT EXISTS recall_config(
    id INTEGER PRIMARY KEY CHECK (id=1), enabled INTEGER, knowledge INTEGER, suggest INTEGER);
CREATE TABLE IF NOT EXISTS recall_facts(
    name TEXT PRIMARY KEY, key TEXT NOT NULL, text TEXT NOT NULL, sha256 TEXT NOT NULL,
    origin TEXT NOT NULL, session TEXT, run_id TEXT, updated_at INTEGER DEFAULT(unixepoch()));
CREATE TABLE IF NOT EXISTS recall_pending(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, key TEXT NOT NULL, text TEXT NOT NULL, sha256 TEXT NOT NULL,
    origin TEXT NOT NULL, session TEXT, run_id TEXT, updated_at INTEGER DEFAULT(unixepoch()),
    UNIQUE(name,sha256));
"""
ACTIONS = {
    **rc.ACTIONS,
    "configure": {"enabled","knowledge","suggest"}, "status":set(), "preview":{"query"},
    "resolve":{"run_id","label"}, "history":{"key"},
    "restore":{"key","revision","current_revision"}, "pin":{"key","revision","pinned"},
    "merge":{"key","revision","id","text"}, "feedback":{"run_id","label","vote"},
    "lesson":{"run_id","outcome","key","text"},
    "propose":{"key","text"}, "propose_plugin":{"proposal","sha256"},
    "accept":{"id","previous_sha256"}, "dismiss":{"id"}, "forget":{"key","sha256"}, "clear":{"confirm"},
}
OPTIONAL = {"accept":{"previous_revision"}, "forget":{"revision"}, "feedback":{"correction"},
            "lesson":{"plugin_sha256"}}

ASK = re.compile(r"[?？]|什么|哪[里个些天一位]|多少|怎么|如何|谁|何时|回忆|告诉我|知识库|记得|查[找询下]|"
                 r"\b(what|when|where|which|who|why|how|recall|look up|tell me)\b", re.I)
REMEMBER = re.compile(r"^(?:(?:请|帮我|请帮我)?记(?:住|下)|(?:请)?记录(?:一下)?|(?:please )?remember\b)"
                      r"[\s:：,，]*(.+)", re.I)
PREFERENCE = re.compile(r"^(?:我(?:更)?(?:偏好|喜欢|习惯)|(?:本项目|这个项目)(?:统一|默认|约定|使用|采用)|"
                        r"i prefer\b|this project uses\b)", re.I)
STOP = _terms("什么 记忆 知识库 请问 多少 查找 如何 告诉我 查询 记得 回忆 的是 是什 么是 里有 "
              "this that the what which have how why about who where when with your tell project for and from is are")


def safe(text):
    return isinstance(text,str) and "{{secret:" not in text and "\0" not in text and not detect(text)


def candidate(key, text):
    if not isinstance(key,str) or not isinstance(text,str):
        raise ValueError("expected memory fields")
    key, text = key.strip(),text.strip()
    if (not 1 <= len(key) <= 100 or not key.isprintable() or not 1 <= len(text.encode()) <= 2048
            or not safe(key+"="+text)):
        raise ValueError("invalid or sensitive memory")
    return key, text


def name(key):
    return " ".join(unicodedata.normalize("NFKC",key).casefold().split())


def extract(text):
    """Keep the user's exact statement. No assistant inference can silently supply a fact."""
    text=text.strip()
    if len(text)>700 or "\n" in text or "?" in text or "？" in text or not safe(text):
        return
    match=REMEMBER.match(text)
    if match:
        text=match[1].strip()
    elif not PREFERENCE.match(text):
        return
    key=re.split(r"[:：=]|(?:是|为|改用|改成|改为|使用|采用)|\s+(?:is|uses)\s+", text,maxsplit=1,flags=re.I)[0].strip()
    try:
        return candidate((key or text)[:64],text)
    except ValueError:
        return


def terms(text):
    # Do not use a Chinese possessive particle plus its neighbour as a subject match.
    return _terms(text.replace("的"," "))-STOP


def weight(wanted, key, text):
    # Match the actual excerpt more strongly than a title shared by all pages.
    return 2*len(wanted & terms(text)) + len(wanted & terms(key))


def lexical_match(wanted, glyphs, row):
    title,body=terms(row["key"]),terms(row["text"])
    matched=wanted & (title|body)
    if not matched:
        return 0,set(),title
    # A partial title can share an attribute with an entirely different subject.
    # Distinct CJK characters can break ties, but cannot trigger a match alone.
    key=row["key"].strip()
    extra=set()
    if matched<wanted and title-wanted:
        if len(matched)==1:
            extra=(glyphs & set(key))-set("".join(matched))
            if not extra:
                return 0,set(),title
        if matched<=title and key[:2] not in wanted and key[-2:] in matched and not key.isascii():
            return 0,set(),title
    score=2*len(wanted & body)+len(wanted & title)+.5*len(extra)
    return score,matched|extra,title


def select_sources(wanted, rows):
    """Decide eligibility by relevance before applying time and feedback bonuses."""
    ranked=[]
    now=time.time()
    glyphs={c for c in "".join(wanted) if "\u3400"<=c<="\u9fff"}
    for row in rows:
        if row.get("wrong"):
            continue
        semantic=row.pop("_semantic",0)
        score,matched,title=lexical_match(wanted,glyphs,row)
        if row.pop("_alias_hit",False):
            score=max(score,3*len(wanted))
            matched=wanted
        if score or semantic>=.86:
            ranked.append((score*versions.rank(row,now),score,semantic,matched,title,row))
    ranked.sort(key=lambda entry:entry[:3],reverse=True)
    best=max((r[1] for r in ranked),default=0)
    strongest=max((r[2] for r in ranked),default=0)
    # If multiple topics match only the same shared attribute, avoid guessing the missing subject.
    leaders=[r for r in ranked if r[1]==best]
    shared=leaders[0][3] if leaders else set()
    ambiguous=(len({frozenset(r[4]) for r in leaders})>1 and shared<wanted
               and all(r[3]==shared and not r[4]<=wanted for r in leaders))
    result=[]
    seen=set()
    for _,score,similarity,matched,_,row in ranked:
        # Do not pad the answer with other topics whose only evidence is a strict subset.
        # Keep a strong independent semantic neighbour even with no common lexical tokens.
        specific=not ambiguous and score and score>=0.55*best and not matched<shared
        if not (specific or similarity>=0.86 and similarity==strongest):
            continue
        if row["text"] not in seen:
            result.append(row)
            seen.add(row["text"])
            if len(result)==5:
                break
    return result


def references(rows):
    return [{k:v for k,v in row.items() if k!="text"} for row in rows]


async def quick_alias(gateway):
    if gateway.project == "gateway":
        try:
            alias, _ = await local_model.select(gateway)
            return alias
        except GatewayFailure:
            return None


def verified_run(store, rid, alias=None):
    """An alias alone can be reused for a different endpoint after restart."""
    proof = store.last(rid, "local_memory_source")
    model = store.last(rid, "model") or {}
    return bool(proof and proof["model"] == model.get("model") and proof["request_id"] == model.get("request_id")
                and (not alias or proof["model"] == alias))


class Recall:
    def __init__(self, store, vectors):
        self.db = store.db
        self.db.executescript(DDL)
        versions.install(self.db)
        rc.install(self.db)
        self.store=store
        self.vectors = vectors
        self.revision = 0

    def settings(self):
        row = self.db.execute("SELECT enabled,knowledge,suggest FROM recall_config").fetchone()
        return ({k:bool(row[k]) for k in row.keys()} if row else
                {"enabled":False,"knowledge":False,"suggest":False})

    def status(self):
        items=versions.active(self.db)
        current={name(item["key"]):item for item in items}
        titles=[(terms(v["key"]),v) for v in items]
        pending=[]
        for row in self.db.execute("""SELECT id,key,text,sha256,origin,session,run_id,updated_at
                                      FROM recall_pending ORDER BY rowid DESC"""):
            stored=current.get(name(row["key"]),{})
            entry=dict(row) | dict(conflict=bool(stored),previous_sha256=stored.get("sha256"),
                                  previous_text=stored.get("text"),previous_revision=stored.get("revision"))
            # Suggestions only. A related topic can never be changed based on similarity alone.
            wanted=terms(row["key"])
            best=0
            for tokens,value in ([] if stored else titles):
                shared=wanted & tokens
                same_text=row["sha256"]==value["sha256"]
                ratio=1 if same_text else len(shared)/max(1,len(wanted|tokens))
                if (same_text or len(shared)>=2 and ratio>=.4) and ratio>best:
                    best=ratio
                    entry["overlap"]={k:value[k] for k in ("key","text","revision","sha256")}
            pending.append(entry)
        imports=rc.decorate(self.db,items,pending)
        return self.settings() | dict(items=items,total=len(items),pending=pending,pending_total=len(pending),imports=imports)

    def learn_workflow(self,receipt):
        """Called by the local workflow host after execution, never by a model or plugin."""
        with self.db:
            pending=rc.from_workflow(self,receipt)
        if pending:
            self.revision+=1
        return pending

    def propose(self, key, text, origin, run=None):
        key,text=candidate(key,text)
        digest=sha256(text.encode()).hexdigest()
        if self.db.execute("SELECT 1 FROM recall_facts WHERE name=? AND sha256=?", (name(key),digest)).fetchone():
            return
        row=self.db.execute("""INSERT OR IGNORE INTO recall_pending(id,name,key,text,sha256,origin,session,run_id)
                VALUES(?,?,?,?,?,?,?,?) RETURNING id""",
                (uid(),name(key),key,text,digest,origin,run and run["session"],run and run["id"])).fetchone()
        return row and row[0]

    def _reference(self,rid,label):
        receipt=self.store.last(rid,"native_recall") or {}
        ref=next((r for r in receipt.get("sources",[]) if r["label"]==label),None)
        if ref and (text:=self._read(ref)):
            return ref | {"text":text}
        raise Conflict("recall source changed")

    def _review(self,data):
        rid=data["run_id"]
        ref=self._reference(rid,data["label"])
        run=self.store.run(rid)
        if run["state"]!="completed" or ref["kind"]!="memory":
            raise ValueError("expected a completed memory citation")
        versions.vote(self.db,rid,ref,data["vote"])
        if "correction" in data:
            if data["vote"]!="wrong":
                raise ValueError("a correction requires a wrong vote")
            self.propose(ref["key"],data["correction"],"correction",run)

    def learn_test(self,rid,profile):
        """Derive only a bounded statement from a local full test receipt."""
        prefs=self.settings()
        if not prefs["enabled"] or not prefs["suggest"]:
            return
        tests=self.store.records(rid,"test_result")
        if not tests or tests[-1].get("scope")!="full" or tests[-1].get("state")!="succeeded":
            return
        recovery=any(t.get("state")=="failed" for t in tests[:-1])
        note="遇到失败后，同一运行再次验证并通过全量测试。" if recovery else "该运行通过全量测试。"
        item=self.propose("项目测试经验 "+profile,profile+" 预设验证记录。"+note+"下次修改仍需重新测试。",
                          "recovery" if recovery else "verified",self.store.run(rid))
        if item:
            self.store.event(rid,"memory_candidate",{"id":item})

    def _accept(self,data):
        row=self.db.execute("SELECT * FROM recall_pending WHERE id=?",(data["id"],)).fetchone()
        if not row:
            raise Conflict("candidate changed")
        if data["action"]=="merge":
            topic=name(data["key"])
            versions.current(self.db,topic,data["revision"])
            key,text=candidate(data["key"],data["text"])
            digest=sha256(text.encode()).hexdigest()
            origin="merge"
        else:
            topic=row["name"]
            prior=self.db.execute("SELECT revision,sha256 FROM recall_active WHERE name=?",(topic,)).fetchone()
            if (prior["sha256"] if prior else None)!=data["previous_sha256"]:
                raise Conflict("memory changed")
            if "previous_revision" in data and (prior or data["previous_revision"] is not None):
                versions.current(self.db,topic,data["previous_revision"])
            key,text,digest,origin=row["key"],row["text"],row["sha256"],row["origin"]
        self.db.execute("""INSERT OR REPLACE INTO recall_facts(name,key,text,sha256,origin,session,run_id)
                           VALUES(?,?,?,?,?,?,?)""",(topic,key,text,digest,origin,row["session"],row["run_id"]))
        versions.record(self.db,topic)
        if data["action"]=="accept":
            rc.attach(self.db,topic,pending=row["id"])
        self.db.execute("DELETE FROM recall_pending WHERE id=?",(row["id"],))

    def change(self, action, data, *, quick=None):
        if action=="configure":
            if not all(type(data[k]) is bool for k in ACTIONS[action]):
                raise ValueError("expected boolean settings")
            self.db.execute("INSERT OR REPLACE INTO recall_config VALUES(1,:enabled,:knowledge,:suggest)",data)
        elif action=="propose":
            self.propose(data["key"],data["text"],"owner")
        elif action=="propose_plugin":
            from .plugin_sdk import validate_memory
            item=validate_memory(data["proposal"],data["sha256"])
            self.propose(item["key"],item["text"],"plugin")
        elif action in ("accept","merge"):
            self._accept(data)
        elif action=="restore":
            versions.restore(self.db,name(data["key"]),data["revision"],data["current_revision"])
            rc.attach(self.db,name(data["key"]),restored=data["revision"])
        elif action=="aliases":
            rc.aliases(self.db,data)
        elif action=="import_selected":
            rc.stage(self,data)
        elif action=="revoke_import":
            rc.revoke(self.db,data["sha256"])
        elif action=="pin":
            if type(data["pinned"]) is not bool:
                raise ValueError("expected boolean")
            versions.current(self.db,name(data["key"]),data["revision"])
            self.db.execute("UPDATE recall_versions SET pinned=? WHERE revision=?",(data["pinned"],data["revision"]))
        elif action=="feedback":
            self._review(data)
        elif action=="lesson":
            outcome=data["outcome"]
            run=self.store.run(data["run_id"])
            states={"success":{"completed"},"correction":{"completed","blocked"}}
            model=self.store.last(run["id"],"model") or {}
            if (not isinstance(outcome,str) or run["state"] not in states.get(outcome,())
                    or not (verified_run(self.store, run["id"], quick) if quick else model.get("model")=="qwen4")):
                raise ValueError("expected an existing local run and valid outcome")
            if "plugin_sha256" in data:
                from .plugin_sdk import lesson
                offer=lesson(data["key"],data["text"],outcome=outcome)
                if offer["sha256"]!=data["plugin_sha256"]:
                    raise ValueError("plugin proposal changed")
                outcome="plugin_"+outcome
            self.propose(data["key"],data["text"],outcome,run)
        elif action=="dismiss":
            if not self.db.execute("DELETE FROM recall_pending WHERE id=?",(data["id"],)).rowcount:
                raise Conflict("candidate changed")
        elif action=="forget":
            if "revision" in data:
                versions.current(self.db,name(data["key"]),data["revision"])
            if not self.db.execute("DELETE FROM recall_facts WHERE key=? AND sha256=?",
                                   (data["key"],data["sha256"])).rowcount:
                raise Conflict("memory changed")
            self.db.execute("DELETE FROM recall_pending WHERE name=?",(name(data["key"]),))
            self.db.execute("DELETE FROM recall_versions WHERE name=?",(name(data["key"]),))
        elif action=="clear":
            if data["confirm"] is not True:
                raise ValueError("clear requires confirmation")
            self.db.execute("DELETE FROM recall_pending")
            self.db.execute("DELETE FROM recall_facts")
            self.db.execute("DELETE FROM recall_versions")

    async def handle(self,data,engine):
        action=data.get("action")
        if (not isinstance(action,str) or action not in ACTIONS or not ACTIONS[action]<=data.keys()
                or data.keys()-{"action"}-ACTIONS[action]-OPTIONAL.get(action,set())
                or any(not isinstance(data[k],str) for k in ("id","key","sha256","run_id","label") if k in data)):
            raise ValueError("invalid recall request")
        quick = None
        if action not in ("status", "resolve", "history", "preview", "dismiss", "forget", "clear"):
            quick = await quick_alias(engine.gateway)
            if engine.gateway.project != "strata" and not quick:
                raise Conflict("local model required")
        if action=="export_selected":
            return rc.export(self.db,data["picks"])
        if action=="preview_import":
            return rc.preview(self.db,data["bundle"])
        if action=="resolve":
            return {"source":self._reference(data["run_id"],data["label"])}
        if action=="history":
            return versions.history(self.db,name(data["key"]))
        if action=="preview":
            q=data["query"]
            if not safe(q) or not q.strip() or len(q)>4096:
                raise ValueError("invalid query")
            return await self.lookup(q,engine,quick=await quick_alias(engine.gateway))
        if action!="status":
            with self.db:
                self.change(action,data,quick=quick)
            self.revision+=1
        return self.status()

    async def _knowledge(self,query,engine,wanted):
        vectors=self.vectors
        if not vectors or not vectors.store.path.is_file():
            return [],"no_index"
        try:
            info=await vectors.handle({"action":"stats"},engine)
            if not any(s["model"]=="embed-local" for s in info["spaces"]):
                return [],"no_local_index"
            try:
                result=await vectors.handle(dict(action="search",model="embed-local",query=query,
                                                 modalities=["text"],limit=6),engine)
                scope={k:result[k] for k in ("model","version","space","dimensions")}
                # Require lexical agreement or a strong semantic match. Never quote nearest noise by default.
                records=[v | scope for v in result["hits"] if v["text"] and
                         (weight(wanted,v["source"].get("title",""),v["text"]) or v["cosine"]>=0.86)]
                method="hybrid"
            except (httpx.HTTPError, GatewayFailure, ValueError):
                async with vectors.lock:
                    records=await asyncio.to_thread(self._lexical,wanted)
                method="lexical"
        except (sqlite3.Error, OSError, ValueError):
            return [],"index_unavailable"
        rows=[]
        for r in records:
            ref=r["source"]
            rows.append(dict(kind="knowledge",key=ref.get("title") or r["source_id"],sha256=r["digest"],
                _semantic=r.get("cosine",0),
                text=excerpt(r["text"],1200),source_id=r["source_id"],entry_id=r["id"],method=method,
                **{k:r[k] for k in ("model","version","space","dimensions")},
                **{k:ref[k] for k in ("page","index","start","end","doc","branch","asset_id") if k in ref}))
        return rows,method

    def _lexical(self,wanted):
        from .vector_store import SOURCE_KEY
        from heapq import nlargest
        with self.vectors.store.connect() as db:
            rows=db.execute(f"""SELECT id,digest,body AS text,source,{SOURCE_KEY} AS source_id,
                               model,version,space,dimensions FROM entries JOIN spaces USING(sid)
                               WHERE project=? AND model='embed-local' AND body<>'' AND native=1
                               ORDER BY sid DESC,id""", (self.vectors.store.project,))
            def scored():
                for row in rows:
                    ref=json.loads(row["source"])
                    score=weight(wanted,ref.get("title",""),row["text"])
                    if score:
                        yield score,dict(row) | {"source":ref}
            return [r for _,r in nlargest(6,scored(),key=lambda pair:pair[0])]

    async def lookup(self,query,engine,*,quick=None):
        wanted=terms(query)
        if not wanted:
            return dict(sources=[],reason="no_terms")
        knowledge,method=[],None
        if self.settings()["knowledge"] and (engine.gateway.project=="strata" or quick):
            knowledge,method=await self._knowledge(query,engine,wanted)
        aliases=rc.matching_aliases(self.db,query)
        facts=[r | {"kind":"memory","_alias_hit":r["revision"] in aliases} for r in versions.active(self.db)]
        result=select_sources(wanted, facts+knowledge)
        return dict(sources=result,reason=method or ("memory" if result else "no_match"))

    async def prepare(self,run,engine,*,quick=None):
        """Only independent local questions participate. Commands, tools and model output cannot nominate facts."""
        prefs=self.settings()
        if (not prefs["enabled"] or run["steps"] or (engine.gateway.project!="strata" and not quick)
                or run["selector"] not in {"role:main","model:" + (quick or "qwen4")}):
            return
        query=run["original"].strip()
        if len(query)>4096 or not safe(query):
            return
        nomination=extract(query) if prefs["suggest"] else None
        if not nomination and not ASK.search(query):
            return
        revision=self.revision
        try:
            alias = quick or (await local_model.select(engine.gateway))[0]
        except GatewayFailure:
            return
        context=dict(sources=[],reason="candidate") if nomination else await self.lookup(query,engine,quick=quick)
        # A project note can be the only match. Keep its answer out of future cloud history too.
        notes = await self.store.memory.recall(query) if quick and not nomination else []
        if notes and not context["sources"]:
            context["reason"] = "project"
        if revision!=self.revision or not (nomination or context["sources"] or notes):
            return
        return context | {"nomination":nomination,"revision":revision,"model":alias,"project_notes":notes}

    def _read(self,ref):
        if ref["kind"]=="memory":
            found=self.db.execute("""SELECT text FROM recall_active WHERE key=? AND sha256=?
                                 AND origin=? AND session IS ? AND run_id IS ? AND revision=?""",
                                 (ref["key"],ref["sha256"],ref["origin"],ref["session"],ref["run_id"],
                                  ref.get("revision"))).fetchone()
            return found and found["text"]
        from .vector_store import SOURCE_KEY
        store=self.vectors.store
        if not store.path.exists():
            return
        with store.connect() as db:
            current=db.execute(f"""SELECT body,source FROM entries JOIN spaces USING(sid)
                WHERE project=? AND model=? AND version=? AND space=? AND dimensions=?
                  AND id=? AND digest=? AND {SOURCE_KEY}=?""",
                (store.project,ref["model"],ref["version"],ref["space"],ref["dimensions"],
                 ref["entry_id"],ref["sha256"],ref["source_id"])).fetchone()
        if current:
            source=json.loads(current["source"])
            if (source.get("title") or ref["source_id"])==ref["key"] and all(
                    source.get(k)==ref.get(k) for k in ("index","page","start","end","doc","branch","asset_id")):
                return current["body"]

    def current(self,context,notes):
        return self.revision==context["revision"] and all(
            self._read(row) for row in notes if "label" in row)
