"""Local receipt learning and cross-project memory exchange. No files, paths or tools are executed."""
from hashlib import sha256
import json
import re
from uuid import uuid4

from .clients import encode
from .store import Conflict
from . import recall_history as versions


ACTIONS = {
    "export_selected":{"picks"}, "preview_import":{"bundle"},
    "import_selected":{"bundle","sha256","keys"}, "revoke_import":{"sha256"},
    "aliases":{"key","revision","aliases"},
}
SCHEMA="miao.transfer.v1"
DDL="""
CREATE TABLE IF NOT EXISTS recall_identity(
    id INTEGER PRIMARY KEY CHECK(id=1), source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recall_tags(
    revision INTEGER PRIMARY KEY REFERENCES recall_versions(revision) ON DELETE CASCADE,
    tags TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recall_provenance(
    pending TEXT UNIQUE REFERENCES recall_pending(id) ON DELETE CASCADE,
    revision INTEGER UNIQUE REFERENCES recall_versions(revision) ON DELETE CASCADE,
    package TEXT, source TEXT, evidence TEXT,
    CHECK((pending IS NULL)!=(revision IS NULL)));
"""


def install(db):
    db.executescript(DDL)
    with db:
        db.execute("INSERT OR IGNORE INTO recall_identity VALUES(1,?)",(uuid4().hex,))


def identity(db):
    return db.execute("SELECT source FROM recall_identity WHERE id=1").fetchone()[0]


def digest(data):
    return sha256(encode(data).encode()).hexdigest()


def bundle(source,items):
    """A digest binds selection and content. It does not certify an author."""
    from .recall_b8 import candidate, name
    if (not isinstance(source,str) or not re.fullmatch("[a-f0-9]{32}",source)
            or not isinstance(items,list) or not 1<=len(items)<=12):
        raise ValueError("expected 1 to 12 selected memories")
    names=set()
    for item in items:
        if (not isinstance(item,dict) or set(item)!={"key","text","revision"}
                or type(item["revision"]) is not int or not 0<item["revision"]<2**53):
            raise ValueError("invalid fact")
        key,text=candidate(item["key"],item["text"])
        if key!=item["key"] or text!=item["text"] or name(key) in names:
            raise ValueError("expected unique normalized topics")
        names.add(name(key))
    data=dict(schema=SCHEMA,source=source,items=items)
    return data|dict(sha256=digest(data))


def check(data):
    if not isinstance(data,dict) or set(data)!={"schema","source","items","sha256"}:
        raise ValueError("expected memory bundle")
    verified=bundle(data["source"],data["items"])
    if data!=verified:
        raise ValueError("memory bundle changed")
    return verified


def export(db,picks):
    from .recall_b8 import name
    if not isinstance(picks,list) or not 1<=len(picks)<=12:
        raise ValueError("select 1 to 12 memories")
    items=[]
    for pick in picks:
        if not isinstance(pick,dict) or set(pick)!={"key","revision"} or not isinstance(pick["key"],str):
            raise ValueError("missing topic version")
        versions.current(db,name(pick["key"]),pick["revision"])
        row=db.execute("""SELECT key,text,revision FROM recall_active
                 WHERE revision=? AND NOT EXISTS(
                    SELECT 1 FROM recall_votes WHERE revision=recall_active.revision AND vote='wrong')""",
                       (pick["revision"],)).fetchone()
        if not row:
            raise Conflict("paused facts are not transferable")
        items.append(dict(row))
    data=bundle(identity(db),items)
    return dict(bundle=data,sha256=data["sha256"])


def preview(db,data):
    from .recall_b8 import name
    valid=check(data)
    if valid["source"]==identity(db):
        raise ValueError("refusing self import")
    output=[]
    for item in valid["items"]:
        prior=db.execute("SELECT revision,text FROM recall_active WHERE name=?",(name(item["key"]),)).fetchone()
        output.append(item|dict(conflict=prior is not None,previous_revision=prior and prior["revision"],
                                previous_text=prior and prior["text"]))
    return dict(items=output,sha256=valid["sha256"],source=valid["source"])


def stage(recall,data):
    valid=preview(recall.db,data["bundle"])
    keys=data["keys"]
    if (data["sha256"]!=valid["sha256"] or not isinstance(keys,list) or not keys
            or not all(isinstance(k,str) for k in keys) or len(keys)!=len(set(keys))
            or set(keys)-{r["key"] for r in valid["items"]}):
        raise ValueError("select reviewed topics")
    for item in valid["items"]:
        if item["key"] in keys:
            pending=recall.propose(item["key"],item["text"],"transfer")
            if pending:
                recall.db.execute("INSERT INTO recall_provenance(pending,package,source) VALUES(?,?,?)",
                                  (pending,valid["sha256"],valid["source"]))


def attach(db,topic,*,pending=None,restored=None):
    """Retain lineage on adoption and restoration, never copy a user's vote or command."""
    current=db.execute("SELECT revision FROM recall_active WHERE name=?",(topic,)).fetchone()[0]
    if pending:
        db.execute("UPDATE recall_provenance SET pending=NULL,revision=? WHERE pending=?",(current,pending))
    elif restored:
        db.execute("""INSERT INTO recall_provenance(revision,package,source,evidence)
                      SELECT ?,package,source,evidence FROM recall_provenance WHERE revision=?""",
                   (current,restored))


def revoke(db,package):
    """A later local edit survives. A covered local predecessor gets a fresh revision."""
    if not db.execute("SELECT 1 FROM recall_provenance WHERE package=?",(package,)).fetchone():
        raise Conflict("import no longer present")
    db.execute("""DELETE FROM recall_pending WHERE id IN
                  (SELECT pending FROM recall_provenance WHERE package=?)""",(package,))
    current=db.execute("""SELECT a.name,a.revision FROM recall_active a
                          JOIN recall_provenance p USING(revision) WHERE p.package=?""",(package,)).fetchall()
    for topic,rev in current:
        prior=db.execute("""SELECT max(v.revision) FROM recall_versions v
                           LEFT JOIN recall_provenance p USING(revision)
                           WHERE v.name=? AND p.package IS NOT ?""",(topic,package)).fetchone()[0]
        if prior:
            versions.restore(db,topic,prior,rev)
            attach(db,topic,restored=prior)
        else:
            db.execute("DELETE FROM recall_facts WHERE name=?",(topic,))
    db.execute("""DELETE FROM recall_versions WHERE revision IN
                  (SELECT revision FROM recall_provenance WHERE package=?)""",(package,))


def aliases(db,data):
    from .recall_b8 import candidate,name
    topic=name(data["key"])
    versions.current(db,topic,data["revision"])
    tags=data["aliases"]
    if not isinstance(tags,list) or len(tags)>8:
        raise ValueError("expected up to eight aliases")
    active={name(v["key"]) for v in versions.active(db)}
    for rev,raw in db.execute("SELECT revision,tags FROM recall_tags JOIN recall_active USING(revision)"):
        if rev!=data["revision"]:
            active.update(name(t) for t in json.loads(raw))
    for tag in tags:
        label,_=candidate(tag,"tag")
        if label!=tag or not 2<=len(tag)<=60 or name(label) in active:
            raise ValueError("invalid or duplicate alias")
        active.add(name(label))
    db.execute("INSERT OR REPLACE INTO recall_tags VALUES(?,?)",(data["revision"],encode(tags)))


def decorate(db,items,pending):
    by_version={r["revision"]:r for r in items}
    by_candidate={r["id"]:r for r in pending}
    for rev,raw in db.execute("SELECT revision,tags FROM recall_tags JOIN recall_active USING(revision)"):
        if rev in by_version:
            by_version[rev]["aliases"]=json.loads(raw)
    summary={}
    for row in db.execute("SELECT * FROM recall_provenance"):
        item=by_candidate.get(row["pending"]) or by_version.get(row["revision"])
        if row["package"]:
            group=summary.setdefault(row["package"],dict(sha256=row["package"],source=row["source"],
                                                       pending=0,active=0,archived=0))
            group["pending" if row["pending"] else "active" if item else "archived"]+=1
            if item:
                item.update(transfer_sha256=row["package"],transfer_source=row["source"])
        if row["evidence"] and item:
            item["evidence"]=json.loads(row["evidence"])
    return list(summary.values())


def matching_aliases(db,query):
    """Resolve owner-provided synonyms using phrases, never arbitrary substrings of Latin words."""
    from .recall_b8 import name
    q=name(query)
    hits=set()
    topics={r[0] for r in db.execute("SELECT name FROM recall_active")}
    for rev,raw in db.execute("SELECT revision,tags FROM recall_tags JOIN recall_active USING(revision)"):
        for tag in json.loads(raw):
            label=name(tag)
            if label in topics:
                continue
            if (re.search(r"(?<![a-z0-9_])"+re.escape(label)+r"(?![a-z0-9_])",q) if label.isascii()
                    else label in q):
                hits.add(rev)
                break
    return hits


# Only display closed, trusted tool names. Never put failed operations' arguments, paths,
# prompt text, artifact bytes, stderr, model explanations or the task brief in memory.
READBACK={"visio_write":{"visio_inspect","check"},"blender_write":{"blender_inspect","check"},
          "write_text":{"read","check","browse"},"publish":{"browse","check"},
          "draw":{"inspect","check"},"scene":{"inspect","check"}}


def from_workflow(recall,receipt):
    prefs=recall.settings()
    if not (prefs["enabled"] and prefs["suggest"] and isinstance(receipt,dict)
            and receipt.get("status")=="completed"):
        return []
    rid,steps=receipt.get("id"),receipt.get("steps")
    if not isinstance(rid,str) or not re.fullmatch("[a-zA-Z0-9_-]{1,96}",rid) or not isinstance(steps,list):
        return []
    outcomes={}
    def category(row):
        from .recall_b8 import safe
        code=row.get("error_code")
        return code if isinstance(code,str) and re.fullmatch("[a-z_]{2,40}",code) and safe(code) else "failed"
    for step in steps:
        if not isinstance(step,dict):
            continue
        tool,status,artifact=(step.get(k) for k in ("tool","status","artifact"))
        if not isinstance(tool,str) or not isinstance(artifact,str) or not artifact:
            continue
        if tool in READBACK:
            key=(tool,artifact)
            pair=outcomes.setdefault(key,dict(tool=tool,code=None,fix=None,verify=None))
            pair.update(fix=None,verify=None)
            if status=="failed":
                pair["code"]=category(step)
            elif status=="ok":
                pair["fix"]=tool
        for (writer,path),pair in outcomes.items():
            if tool in READBACK[writer] and artifact==path and pair["fix"]:
                if status=="failed":
                    # The previous artifact was rejected. A bare second check is not a repair.
                    pair.update(code=category(step),fix=None,verify=None)
                elif status=="verified":
                    pair["verify"]=tool
    pending=[]
    for pair in outcomes.values():
        if not pair["verify"]:
            continue
        recovery=bool(pair["code"])
        tool=pair["tool"]
        key=f"跨应用经验 {tool}"+(" "+pair["code"] if recovery else "")
        intro=f"曾遇到 {pair['code']}，更正后再写入。" if recovery else "完成写入。"
        text=f"{tool} {intro}同一产物经 {pair['verify']} 独立回读验证。下次仍需重新核验。"
        ident=recall.propose(key,text,"workflow_recovery" if recovery else "workflow_verified")
        if ident:
            evidence=pair|dict(id=rid,sha256=digest(receipt))
            recall.db.execute("INSERT INTO recall_provenance(pending,evidence) VALUES(?,?)",
                              (ident,encode(evidence)))
            pending.append(ident)
    return pending
