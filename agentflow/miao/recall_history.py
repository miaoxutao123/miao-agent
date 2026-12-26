"""Versioned owner decisions. Usage and feedback apply to one exact version only."""
import math

from .store import Conflict


DDL = """
CREATE TABLE IF NOT EXISTS recall_versions(
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, key TEXT NOT NULL, text TEXT NOT NULL, sha256 TEXT NOT NULL,
    origin TEXT NOT NULL, session TEXT, run_id TEXT, updated_at INTEGER NOT NULL,
    restored_from INTEGER, uses INTEGER NOT NULL DEFAULT 0, last_used INTEGER, pinned INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS recall_versions_topic ON recall_versions(name,revision);
CREATE TABLE IF NOT EXISTS recall_votes(
    run_id TEXT NOT NULL, label TEXT NOT NULL,
    revision INTEGER NOT NULL REFERENCES recall_versions(revision) ON DELETE CASCADE,
    vote TEXT NOT NULL CHECK(vote IN ('helpful','wrong')),
    PRIMARY KEY(run_id,label));
CREATE INDEX IF NOT EXISTS recall_votes_revision ON recall_votes(revision);
CREATE VIEW IF NOT EXISTS recall_active AS
    SELECT v.*, s.versions FROM recall_versions v JOIN
        (SELECT name,MAX(revision) AS revision,COUNT(*) AS versions
         FROM recall_versions GROUP BY name) s USING(name,revision);
"""
FIELDS="name,key,text,sha256,origin,session,run_id,updated_at"
VOTES="""(SELECT COUNT(*) FROM recall_votes WHERE revision=v.revision AND vote='helpful') AS helpful,
         (SELECT COUNT(*) FROM recall_votes WHERE revision=v.revision AND vote='wrong') AS wrong"""


def install(db):
    db.executescript(DDL)
    # Import Beta 8 facts and honour removals made by an older client.
    with db:
        db.execute("DELETE FROM recall_versions WHERE name NOT IN (SELECT name FROM recall_facts)")
        db.execute(f"""INSERT INTO recall_versions({FIELDS})
            SELECT {FIELDS} FROM recall_facts f WHERE NOT EXISTS(
              SELECT 1 FROM recall_active a WHERE a.name=f.name AND a.sha256=f.sha256
                AND a.origin=f.origin AND a.run_id IS f.run_id AND a.session IS f.session AND a.key=f.key)""")


def metrics(r):
    row=dict(r)
    row.pop("name")
    row["pinned"]=bool(row["pinned"])
    # Smoothed owner votes. Never treat appearance in a prompt as a correctness vote.
    row["confidence"]=round((2+row["helpful"])/(3+row["helpful"]+row["wrong"]),4)
    return row


def active(db):
    return [metrics(row) for row in db.execute(f"""SELECT v.*,{VOTES}
                FROM recall_active v ORDER BY pinned DESC,revision DESC""")]


def history(db,topic):
    records=[metrics(r) for r in db.execute(f"""SELECT v.*,{VOTES} FROM recall_versions v
                                        WHERE name=? ORDER BY revision DESC""",(topic,))]
    if not records:
        raise Conflict("topic not found")
    for i,row in enumerate(records):
        row["current"]=i==0
    return dict(key=records[0]["key"],versions=records)


def current(db,topic,revision):
    if type(revision) is not int or not 0<revision<2**63:
        raise ValueError("invalid revision")
    if not db.execute("SELECT 1 FROM recall_active WHERE name=? AND revision=?",(topic,revision)).fetchone():
        raise Conflict("version changed")


def record(db,topic,restored_from=None):
    # Keep recall_facts as the Beta 8 projection. Both writes share the caller's transaction.
    db.execute(f"""INSERT INTO recall_versions({FIELDS},restored_from,pinned)
                  SELECT {FIELDS},?,COALESCE((SELECT pinned FROM recall_active WHERE name=?),0)
                  FROM recall_facts WHERE name=?""",(restored_from,topic,topic))


def restore(db,topic,revision,current_revision):
    current(db,topic,current_revision)
    if type(revision) is not int or not 0<revision<current_revision:
        raise ValueError("expected a previous revision")
    if not db.execute(f"""INSERT OR REPLACE INTO recall_facts({FIELDS})
                    SELECT name,key,text,sha256,origin,session,run_id,unixepoch()
                    FROM recall_versions WHERE name=? AND revision=?""",(topic,revision)).rowcount:
        raise Conflict("version not in this topic")
    record(db,topic,revision)


def rank(row,now):
    """A bounded tie-breaker: a pin never turns an unrelated result into evidence."""
    if "revision" not in row:
        return 1.0
    days=max(0,now-(row["last_used"] or row["updated_at"]))/86400
    freshness=1.0 if row["pinned"] else 2**(-days/90)
    return (0.72+0.20*freshness+0.04*min(3,math.log2(1+row["uses"]))
            +0.12*row["confidence"]+0.12*row["pinned"])


def remember_use(db,refs):
    for row in refs:
        if "revision" in row:
            db.execute("""UPDATE recall_versions SET uses=uses+1,last_used=unixepoch()
                       WHERE revision=? AND revision IN (SELECT revision FROM recall_active)""",
                       (row["revision"],))


def vote(db,rid,ref,choice):
    if choice not in ("helpful","wrong","neutral") or not ref.get("revision"):
        raise ValueError("invalid feedback")
    if choice=="neutral":
        db.execute("DELETE FROM recall_votes WHERE run_id=? AND label=?",(rid,ref["label"]))
    else:
        db.execute("INSERT OR REPLACE INTO recall_votes VALUES(?,?,?,?)",
                   (rid,ref["label"],ref["revision"],choice))
