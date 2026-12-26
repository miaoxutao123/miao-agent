"""Local exact search. Vectors are shared only inside one versioned project space."""
from contextlib import closing, contextmanager
from heapq import nlargest
from itertools import groupby
import json
import math
import operator
from pathlib import Path
import re
import sqlite3
import struct

from .clients import encode

try:
    from math import sumprod
except ImportError:  # Python 3.11
    def sumprod(left, right):
        return math.fsum(map(operator.mul, left, right))


DDL = """
PRAGMA trusted_schema=OFF;
PRAGMA foreign_keys=ON;
PRAGMA secure_delete=ON;
CREATE TABLE IF NOT EXISTS spaces(
    sid INTEGER PRIMARY KEY, project TEXT NOT NULL, model TEXT NOT NULL,
    version TEXT NOT NULL, space TEXT NOT NULL, dimensions INTEGER NOT NULL,
    native INTEGER NOT NULL,
    UNIQUE(project,model,version,space,dimensions));
CREATE TABLE IF NOT EXISTS vectors(
    sid INTEGER REFERENCES spaces ON DELETE CASCADE, digest TEXT NOT NULL,
    unit BLOB NOT NULL, PRIMARY KEY(sid,digest));
CREATE TABLE IF NOT EXISTS entries(
    sid INTEGER NOT NULL, id TEXT NOT NULL, digest TEXT NOT NULL,
    modalities TEXT NOT NULL, body TEXT NOT NULL, metadata TEXT NOT NULL, source TEXT NOT NULL,
    doc TEXT, branch TEXT, PRIMARY KEY(sid,id),
    FOREIGN KEY(sid,digest) REFERENCES vectors(sid,digest));
CREATE INDEX IF NOT EXISTS by_digest ON entries(sid,digest,id);
CREATE INDEX IF NOT EXISTS by_doc ON entries(doc,branch) WHERE doc IS NOT NULL;
"""


# Derive legacy keys on read. Beta 6 can open this database without a migration.
SOURCE_KEY = "coalesce(json_extract(source,'$.source_id'), 'lib:'||branch, 'item:'||id)"
SCOPE_FIELDS = ("model", "version", "space", "dimensions")


def _scope_filter(filters):
    keys = [k for k in SCOPE_FIELDS if k in filters]
    return "".join(" AND " + k + "=?" for k in keys), [filters[k] for k in keys]


def unit_vector(values, dimensions):
    if (not isinstance(values, list) or len(values) != dimensions
            or any(type(x) not in (float, int) or not -1e100 < x < 1e100 for x in values)):
        raise ValueError("invalid embedding")
    norm = math.hypot(*values)
    if not norm:
        raise ValueError("zero embedding")
    return tuple(x / norm for x in values)


def _matches(values, expected):
    return all(type(values.get(k)) is type(v) and values[k] == v for k, v in expected.items())


def _tokens(query):
    # Use bigrams for continuous Chinese text and words for Latin scripts.
    result = set()
    for word in re.findall(r"[一-鿿]+|[^\W_一-鿿]+", query.casefold()):
        if "一" <= word[0] <= "鿿" and len(word) > 1:
            result.update(word[i:i+2] for i in range(len(word) - 1))
        else:
            result.add(word)
    return result


def _lexical(tokens, row):
    if not tokens:
        return 0.0
    content = (row["body"] + " " + row["metadata"] + " " + (row["title"] or "")).casefold()
    return sum(t in content for t in tokens) / len(tokens)


class VectorStore:
    def __init__(self, path, project):
        self.path = Path(path)
        self.project = project

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript(DDL)
            yield db

    def prune_library(self, library_db):
        """Invoked by the library inside the same transaction that removes branches."""
        if not self.path.exists():
            return
        library_db.execute("ATTACH DATABASE ? AS vi", (str(self.path),))
        library_db.execute("PRAGMA vi.secure_delete=ON")
        library_db.execute("""
            DELETE FROM vi.entries AS e WHERE doc IS NOT NULL
            AND sid IN (SELECT sid FROM vi.spaces WHERE project=?)
            AND NOT EXISTS (SELECT 1 FROM main.branches b WHERE b.doc=e.doc AND b.id=e.branch)
        """, (self.project,))
        self._collect(library_db, "vi")

    def reconcile(self, library):
        """Also handle restores from separately backed up versions of the two stores."""
        if not self.path.exists():
            return
        with self.connect() as db:
            if not db.execute("""SELECT 1 FROM spaces JOIN entries USING(sid)
                                 WHERE doc IS NOT NULL AND project=? LIMIT 1""", (self.project,)).fetchone():
                return
        if library is None:
            raise ValueError("missing vector source library")
        with closing(library._connect()) as db, db:
            self.prune_library(db)

    def _collect(self, db, schema="main"):
        db.execute(f"""DELETE FROM {schema}.vectors AS v
            WHERE sid IN (SELECT sid FROM {schema}.spaces WHERE project=?)
            AND NOT EXISTS (SELECT 1 FROM {schema}.entries e
                            WHERE e.sid=v.sid AND e.digest=v.digest)""", (self.project,))

    def stats(self):
        with self.connect() as db:
            rows = db.execute("""
                SELECT model,version,space,dimensions,native,count(*) AS entries,
                       count(DISTINCT digest) AS vectors
                FROM spaces JOIN entries USING(sid) WHERE project=?
                GROUP BY sid ORDER BY model,version,space,dimensions""", (self.project,))
            spaces = [dict(r) for r in rows]
        return dict(spaces=spaces, entries=sum(s["entries"] for s in spaces),
                    vectors=sum(s["vectors"] for s in spaces))

    def _sid(self, db, scope):
        row = db.execute("""SELECT sid FROM spaces WHERE project=? AND model=?
                         AND version=? AND space=? AND dimensions=?""",
                         (self.project, *scope)).fetchone()
        return row[0] if row else None

    def native_dimensions(self, identity):
        with self.connect() as db:
            row = db.execute("""SELECT dimensions FROM spaces WHERE project=?
                              AND model=? AND version=? AND space=? AND native=1""",
                             (self.project, *identity)).fetchone()
            return row[0] if row else None

    def cached(self, scope, digests):
        with self.connect() as db:
            sid = self._sid(db, scope)
            return {d for d in digests if db.execute(
                "SELECT 1 FROM vectors WHERE sid=? AND digest=?", (sid, d)).fetchone()}

    def upsert(self, scope, native, items, vectors, replace_source=None):
        with self.connect() as db:
            db.execute("""INSERT INTO spaces(project,model,version,space,dimensions,native)
                        VALUES(?,?,?,?,?,?) ON CONFLICT(project,model,version,space,dimensions)
                        DO UPDATE SET native=max(native,excluded.native)""", (self.project, *scope, native))
            sid = self._sid(db, scope)
            # Clear old references and install the new revision in one transaction.
            # Keep shared vectors alive until every new reference has been written.
            if replace_source:
                db.execute(f"DELETE FROM entries WHERE sid=? AND {SOURCE_KEY}=?", (sid, replace_source))
            fmt = struct.Struct(f"<{scope[-1]}f")
            for digest, vector in vectors.items():
                db.execute("INSERT OR IGNORE INTO vectors VALUES(?,?,?)", (sid, digest, fmt.pack(*vector)))
            for item in items:
                source = item["source"]
                db.execute("""INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?,?,?,?,?)""",
                           (sid, item["id"], item["digest"], encode(item["modalities"]), item["text"],
                            encode(item["metadata"]), encode(source), source.get("doc"), source.get("branch")))
            self._collect(db)

    def delete(self, ids, filters):
        cond, values = _scope_filter(filters)
        with self.connect() as db:
            changed = db.executemany("DELETE FROM entries WHERE id=? AND sid IN "
                                     "(SELECT sid FROM spaces WHERE project=?" + cond + ")",
                                     [(key, self.project, *values) for key in ids]).rowcount
            self._collect(db)
            return dict(deleted=changed)

    def delete_source(self, key, filters):
        cond, values = _scope_filter(filters)
        with self.connect() as db:
            changed = db.execute(f"DELETE FROM entries WHERE {SOURCE_KEY}=? AND sid IN "
                                 "(SELECT sid FROM spaces WHERE project=?" + cond + ")",
                                 (key, self.project, *values)).rowcount
            self._collect(db)
            return dict(deleted=changed)

    def browse(self, filters, key, offset, limit):
        cond, values = _scope_filter(filters)
        params = [self.project, *values]
        base = " FROM entries JOIN spaces USING(sid) WHERE project=?" + cond
        columns = f"{SOURCE_KEY} AS source_id, model, version, space, dimensions, source, metadata, modalities"
        if key:
            base += f" AND {SOURCE_KEY}=?"
            params.append(key)
            query = f"SELECT {columns}, id, body AS text" + base
            order = " ORDER BY sid, json_extract(source,'$.index'), id"
        else:
            # Only document chunks and excerpts in one branch share a source.
            # Within each group they have identical title, metadata and modalities.
            query = f"SELECT {columns}, count(*) AS entries" + base + " GROUP BY sid, source_id"
            order = " ORDER BY sid DESC, source_id"
        with self.connect() as db:
            db.execute("BEGIN")
            total = db.execute("SELECT count(*) FROM (" + query + ")", params).fetchone()[0]
            rows = db.execute(query + order + " LIMIT ? OFFSET ?", [*params, limit, offset])
            results = []
            for row in rows:
                item = dict(row)
                for field in ("metadata", "source", "modalities"):
                    item[field] = json.loads(item[field])
                if not key:
                    ref = item.pop("source")
                    item["kind"] = ref["kind"]
                    item["title"] = (ref.get("title") or ref.get("asset_id") or
                                     ref.get("doc") or item["source_id"].partition(":")[2])
                results.append(item)
            return {"total":total, "items" if key else "sources":results}

    def search(self, scope, query, text, modalities, limit, hybrid, source_id=None, metadata=None):
        fmt = struct.Struct(f"<{scope[-1]}f")
        terms = _tokens(text) if hybrid else set()

        def candidates(db, sid):
            sql = f"""SELECT id,digest,body,modalities,metadata,source,
                      {SOURCE_KEY} AS source_id, json_extract(source,'$.title') AS title
                      FROM entries WHERE sid=?"""
            params = [sid]
            if source_id:
                sql += f" AND {SOURCE_KEY}=?"
                params.append(source_id)
            rows = db.execute(sql + " ORDER BY digest,id", params)
            if metadata:
                # Restrict references before collapsing equal content across sources.
                rows = (r for r in rows if _matches(json.loads(r["metadata"]), metadata))
            for digest, group in groupby(rows, lambda r: r["digest"]):
                first = next(group)
                kinds = json.loads(first["modalities"])
                if modalities and not modalities.intersection(kinds):
                    continue
                # A metadata-only change doesn't require an embedding refresh.
                best, lexical, count = first, _lexical(terms, first), 1
                for row in group:
                    count += 1
                    value = _lexical(terms, row)
                    if value > lexical:
                        best, lexical = row, value
                blob, = db.execute("SELECT unit FROM vectors WHERE sid=? AND digest=?", (sid,digest)).fetchone()
                if len(blob) != fmt.size:
                    raise ValueError("invalid vector size")
                cosine = sumprod(query, fmt.unpack(blob))
                if not math.isfinite(cosine) or abs(cosine) > 1.00001:
                    raise ValueError("invalid vector data")
                cosine = max(-1.0, min(1.0, cosine))
                score = 0.75 * cosine + 0.25 * lexical if terms else cosine
                yield dict(id=best["id"], source_id=best["source_id"], source=json.loads(best["source"]),
                           metadata=json.loads(best["metadata"]),
                           modalities=kinds, text=best["body"], digest=digest, references=count,
                           cosine=cosine, lexical=lexical, score=score)

        with self.connect() as db:
            db.execute("BEGIN")
            return nlargest(limit, candidates(db, self._sid(db, scope)), key=lambda r: r["score"])
