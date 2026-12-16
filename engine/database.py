"""
database.py - the memory: one database for everything that should outlast a visit.

  projects   a project's inputs, where each came from, its home devices and notes
  files      a project's series (zone load, temperature, uploads) as Parquet
  messages   every chat turn, per project or general
  feedback   thumbs and comments on answers
  logs       what the fetchers, the research agent, the checks and the evals did
  lessons    lessons drawn from feedback and logs; approved ones go into the analyst's instructions

With DATABASE_URL set it is Postgres (e.g. Neon); without one it is a SQLite file, so the same code runs anywhere.
"""
import io
import json
import os
import uuid
from datetime import datetime, timezone

import pandas as pd
import sqlalchemy as sa

from . import DATA, DATABASE

M = sa.MetaData()
T = {
    "projects": sa.Table("projects", M, sa.Column("id", sa.String, primary_key=True), sa.Column("body", sa.Text),
                         sa.Column("updated", sa.String)),
    "files": sa.Table("files", M, sa.Column("project_id", sa.String, primary_key=True),
                      sa.Column("name", sa.String, primary_key=True), sa.Column("data", sa.LargeBinary),
                      sa.Column("meta", sa.Text), sa.Column("updated", sa.String)),
    "messages": sa.Table("messages", M, sa.Column("id", sa.String, primary_key=True), sa.Column("project_id", sa.String),
                         sa.Column("role", sa.String), sa.Column("content", sa.Text), sa.Column("extra", sa.Text),
                         sa.Column("created", sa.String)),
    "feedback": sa.Table("feedback", M, sa.Column("id", sa.String, primary_key=True), sa.Column("message_id", sa.String),
                         sa.Column("rating", sa.Integer), sa.Column("comment", sa.Text), sa.Column("created", sa.String)),
    "logs": sa.Table("logs", M, sa.Column("id", sa.String, primary_key=True), sa.Column("kind", sa.String),
                     sa.Column("project_id", sa.String), sa.Column("summary", sa.Text), sa.Column("detail", sa.Text),
                     sa.Column("created", sa.String)),
    "lessons": sa.Table("lessons", M, sa.Column("id", sa.String, primary_key=True), sa.Column("text", sa.Text),
                        sa.Column("why", sa.Text), sa.Column("status", sa.String), sa.Column("created", sa.String)),
}
_engine = None


def url():
    u = os.environ.get("DATABASE_URL", "").strip().strip('"')
    if u.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg2://" + u.split("://", 1)[1]
    return u or f"sqlite:///{DATABASE / 'local.db'}"


def db():
    global _engine
    old = DATA / "local.db"                             # where the file used to live: move it once, keep its projects
    if old.exists() and not (DATABASE / "local.db").exists():
        DATABASE.mkdir(exist_ok=True)
        old.rename(DATABASE / "local.db")
    if _engine is None:
        _engine = sa.create_engine(url(), pool_pre_ping=True)
        M.create_all(_engine)
    return _engine


def kind():
    return "Postgres" if url().startswith("postgresql") else "SQLite (this machine only)"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new(table, **row):
    row = {"id": uuid.uuid4().hex[:12], "created": now(), **row}
    with db().begin() as c:
        c.execute(T[table].insert().values(**row))
    return row["id"]


def _rows(table, where=None, order="created", limit=None):
    q = sa.select(T[table])
    for k, v in (where or {}).items():
        q = q.where(T[table].c[k] == v)
    q = q.order_by(T[table].c[order].desc())
    with db().connect() as c:
        return [dict(r._mapping) for r in c.execute(q.limit(limit) if limit else q)]


# ---- projects and their files ---------------------------------------------------------------------------------------
def save_project(p):
    stamp = datetime.now(timezone.utc).isoformat()          # to the microsecond: it keys the engine's cache
    p = {**p, "id": p.get("id") or uuid.uuid4().hex[:8], "updated": stamp, "created": p.get("created") or now()}
    with db().begin() as c:
        c.execute(T["projects"].delete().where(T["projects"].c.id == p["id"]))
        c.execute(T["projects"].insert().values(id=p["id"], body=json.dumps(p, default=str), updated=p["updated"]))
    return p


def project(pid):
    rows = _rows("projects", {"id": pid}, order="updated")
    return json.loads(rows[0]["body"]) if rows else None


def projects():
    """Oldest first, so the case stays at the top."""
    return sorted((json.loads(r["body"]) for r in _rows("projects", order="updated")), key=lambda p: p.get("created", p["updated"]))


def delete_project(pid):
    with db().begin() as c:
        for t in ("projects", "files"):
            c.execute(T[t].delete().where(T[t].c[("id" if t == "projects" else "project_id")] == pid))


def put_file(pid, name, df, **meta):
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    with db().begin() as c:
        c.execute(T["files"].delete().where((T["files"].c.project_id == pid) & (T["files"].c.name == name)))
        c.execute(T["files"].insert().values(project_id=pid, name=name, data=buf.getvalue(),
                                             meta=json.dumps(meta, default=str), updated=datetime.now(timezone.utc).isoformat()))


def get_file(pid, name):
    rows = _rows("files", {"project_id": pid, "name": name}, order="updated")
    return pd.read_parquet(io.BytesIO(rows[0]["data"])) if rows else None


def delete_file(pid, name):
    with db().begin() as c:
        c.execute(T["files"].delete().where((T["files"].c.project_id == pid) & (T["files"].c.name == name)))


def put_blob(pid, name, raw, **meta):
    """A file kept as it came (an upload in the chat): bytes, not a table."""
    with db().begin() as c:
        c.execute(T["files"].delete().where((T["files"].c.project_id == pid) & (T["files"].c.name == name)))
        c.execute(T["files"].insert().values(project_id=pid, name=name, data=raw, meta=json.dumps(meta, default=str),
                                             updated=datetime.now(timezone.utc).isoformat()))


def get_blob(pid, name):
    rows = _rows("files", {"project_id": pid, "name": name}, order="updated")
    return bytes(rows[0]["data"]) if rows else None


def file_list(pid):
    with db().connect() as c:
        q = sa.select(T["files"].c.name, T["files"].c.meta, T["files"].c.updated).where(T["files"].c.project_id == pid)
        return {r.name: {**json.loads(r.meta), "updated": r.updated} for r in c.execute(q)}


# ---- chat, feedback, logs, lessons ----------------------------------------------------------------------------------
def add_message(project_id, role, content, **extra):
    return _new("messages", project_id=project_id or "", role=role, content=content, extra=json.dumps(extra, default=str))


def messages(project_id, limit=60):
    rows = _rows("messages", {"project_id": project_id or ""}, limit=limit)[::-1]
    return [{**r, **json.loads(r["extra"] or "{}")} for r in rows]


def clear_messages(project_id):
    with db().begin() as c:
        c.execute(T["messages"].delete().where(T["messages"].c.project_id == (project_id or "")))


def add_feedback(message_id, rating, comment=""):
    return _new("feedback", message_id=message_id, rating=rating, comment=comment)


def feedback(limit=200):
    with db().connect() as c:
        f, m = T["feedback"], T["messages"]
        q = (sa.select(f.c.id, f.c.rating, f.c.comment, f.c.created, m.c.content.label("answer"), m.c.project_id)
             .join(m, m.c.id == f.c.message_id, isouter=True).order_by(f.c.created.desc()).limit(limit))
        return [dict(r._mapping) for r in c.execute(q)]


def log(kind, summary, project_id="", **detail):
    return _new("logs", kind=kind, project_id=project_id, summary=summary, detail=json.dumps(detail, default=str))


def logs(kind=None, limit=100):
    return [{**r, "detail": json.loads(r["detail"] or "{}")} for r in _rows("logs", {"kind": kind} if kind else None,
                                                                              limit=limit)]


def add_lesson(text, why, status="proposed"):
    return _new("lessons", text=text, why=why, status=status)


def lessons(status=None):
    return _rows("lessons", {"status": status} if status else None)


def set_lesson(lid, status):
    with db().begin() as c:
        c.execute(T["lessons"].update().where(T["lessons"].c.id == lid).values(status=status))
