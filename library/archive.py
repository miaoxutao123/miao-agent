"""Offline conversation archive. Imported content is separate from all MiaoAgent state."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import conversations


def _connect(db):
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS convos ("
        "source TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,"
        " text TEXT NOT NULL, favorite INTEGER NOT NULL DEFAULT 0,"
        " original TEXT NOT NULL, PRIMARY KEY(source,id))"
    )
    return conn


def import_data(db, data):
    parsed = conversations.parse(data)
    with closing(_connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO convos(source,id,title,text,original) VALUES(?,?,?,?,?) "
            "ON CONFLICT(source,id) DO UPDATE SET title=excluded.title, "
            "text=excluded.text, original=excluded.original",
            ((r["source"],r["id"],r["title"],r["text"],json.dumps(obj,ensure_ascii=False))
             for r,obj in zip(parsed,data,strict=True)))
    return len(parsed)


def search(db, query="", *, headings=False, favorites=False):
    columns = "source,id,title,favorite" if headings else "source,id,title,favorite,text"
    sql = f"SELECT {columns} FROM convos WHERE (? = 0 OR favorite = 1)"
    args = [int(favorites)]
    if query:
        sql += " AND (instr(lower(title),lower(?)) OR instr(lower(text),lower(?)))"
        args.extend((query, query))
    with closing(_connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) | {"favorite":bool(r["favorite"])}
                for r in conn.execute(sql+" ORDER BY favorite DESC,title COLLATE NOCASE,source,id",args)]


def detail(db, source, id):
    with closing(_connect(db)) as conn:
        row = conn.execute("SELECT text FROM convos WHERE source=? AND id=?", (source,id)).fetchone()
    return row[0] if row else ""


def set_favorite(db, source, id, value):
    with closing(_connect(db)) as conn, conn:
        conn.execute("UPDATE convos SET favorite=? WHERE source=? AND id=?", (int(bool(value)),source,id))


def delete(db, source, id):
    with closing(_connect(db)) as conn, conn:
        conn.execute("DELETE FROM convos WHERE source=? AND id=?", (source,id))


def backup(db, target):
    # Always create a new file, never replace an existing database.
    with Path(target).open("xb"):
        pass
    with closing(_connect(db)) as source, closing(sqlite3.connect(target)) as output:
        source.backup(output)
