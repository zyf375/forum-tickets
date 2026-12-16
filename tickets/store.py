# -*- coding: utf-8 -*-
"""SQLite 数据层：工单与处理记录。

表名固定为 ticket / ticket_log，不依赖论坛的 ORM；可与论坛共用同一个
SQLite 文件（已开启 WAL，避免与论坛的读写互相阻塞）。
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .constants import PRIORITIES, STATUSES

SCHEMA = """
CREATE TABLE IF NOT EXISTS ticket (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    body        TEXT    NOT NULL DEFAULT '',
    category    TEXT    NOT NULL DEFAULT '其他',
    priority    TEXT    NOT NULL DEFAULT 'P2',
    status      TEXT    NOT NULL DEFAULT 'open',
    reporter    TEXT    NOT NULL DEFAULT '',
    assignee    TEXT    NOT NULL DEFAULT '',
    tags        TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL,
    due_at      TEXT    NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS ticket_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL REFERENCES ticket(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL DEFAULT 'event',
    author      TEXT    NOT NULL DEFAULT '',
    text        TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ticket_status  ON ticket(status);
CREATE INDEX IF NOT EXISTS idx_ticket_updated ON ticket(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_log_ticket     ON ticket_log(ticket_id, id);
"""

SORTS = {
    "updated": "updated_at DESC",
    "created": "created_at DESC",
    "priority": "substr(priority, 2, 1) ASC, updated_at DESC",
    "due": "due_at ASC",
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def utcnow():
    return datetime.now(timezone.utc)


class Store(object):
    def __init__(self, path):
        self.path = path

    # ---------- 连接 ----------
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=8000")
        return conn

    @contextmanager
    def _tx(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._tx() as conn:
            conn.executescript(SCHEMA)

    def ping(self):
        with self._tx() as conn:
            conn.execute("SELECT 1").fetchone()

    # ---------- 读 ----------
    def get(self, ticket_id):
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
            if row is None:
                return None
            logs = conn.execute(
                "SELECT * FROM ticket_log WHERE ticket_id = ? ORDER BY id ASC", (ticket_id,)
            ).fetchall()
        item = dict(row)
        item["logs"] = [dict(x) for x in logs]
        return item

    def query(self, status="all", priority="all", category="all", q="", sort="updated", page=1, per_page=20):
        where, args = [], []
        if status in STATUSES:
            where.append("status = ?")
            args.append(status)
        if priority in PRIORITIES:
            where.append("priority = ?")
            args.append(priority)
        if category:
            where.append("category = ?")
            args.append(category)
        if q:
            where.append("(title LIKE ? OR body LIKE ? OR reporter LIKE ? OR assignee LIKE ? OR tags LIKE ?)")
            like = "%" + q + "%"
            args.extend([like] * 5)

        sql_where = (" WHERE " + " AND ".join(where)) if where else ""
        order = SORTS.get(sort, SORTS["updated"])
        page = max(1, int(page))
        offset = (page - 1) * per_page

        with self._tx() as conn:
            total = conn.execute("SELECT COUNT(*) FROM ticket" + sql_where, args).fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM ticket" + sql_where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                args + [per_page, offset],
            ).fetchall()
        return [dict(r) for r in rows], total

    def stats(self):
        now = iso(utcnow())
        with self._tx() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM ticket GROUP BY status").fetchall()
            counts = {r["status"]: r["n"] for r in rows}
            total = sum(counts.values())
            late = conn.execute(
                "SELECT COUNT(*) FROM ticket WHERE status IN ('open','doing') AND due_at < ?", (now,)
            ).fetchone()[0]
            avg = conn.execute(
                "SELECT AVG((julianday(resolved_at) - julianday(created_at)) * 24) FROM ticket"
                " WHERE resolved_at IS NOT NULL"
            ).fetchone()[0]
            cats = conn.execute(
                "SELECT category, COUNT(*) AS n FROM ticket GROUP BY category ORDER BY n DESC"
            ).fetchall()
        return {
            "total": total,
            "open": counts.get("open", 0),
            "doing": counts.get("doing", 0),
            "done": counts.get("done", 0),
            "closed": counts.get("closed", 0),
            "late": late,
            "avg_hours": avg or 0,
            "cats": [(r["category"], r["n"]) for r in cats],
        }

    def export(self):
        with self._tx() as conn:
            tickets = conn.execute("SELECT * FROM ticket ORDER BY id ASC").fetchall()
            logs = conn.execute("SELECT * FROM ticket_log ORDER BY id ASC").fetchall()
        return {
            "exported_at": iso(utcnow()),
            "tickets": [dict(t) for t in tickets],
            "logs": [dict(x) for x in logs],
        }

    # ---------- 写 ----------
    def create(self, title, body, category, priority, reporter, assignee="", tags=""):
        now = utcnow()
        hours = PRIORITIES.get(priority, PRIORITIES["P2"])[1]
        with self._tx() as conn:
            cur = conn.execute(
                "INSERT INTO ticket (title, body, category, priority, status, reporter, assignee, tags,"
                " created_at, updated_at, due_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (title, body, category, priority, "open", reporter, assignee, tags,
                 iso(now), iso(now), iso(now + timedelta(hours=hours))),
            )
            ticket_id = cur.lastrowid
            conn.execute(
                "INSERT INTO ticket_log (ticket_id, kind, author, text, created_at) VALUES (?,?,?,?,?)",
                (ticket_id, "event", reporter, "创建工单", iso(now)),
            )
        return ticket_id

    def set_status(self, ticket_id, status, actor):
        if status not in STATUSES:
            return False
        with self._tx() as conn:
            row = conn.execute("SELECT status FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
            if row is None or row["status"] == status:
                return False
            now = utcnow()
            conn.execute(
                "UPDATE ticket SET status = ?, updated_at = ?, resolved_at = ? WHERE id = ?",
                (status, iso(now), iso(now) if status in ("done", "closed") else None, ticket_id),
            )
            conn.execute(
                "INSERT INTO ticket_log (ticket_id, kind, author, text, created_at) VALUES (?,?,?,?,?)",
                (ticket_id, "event", actor,
                 "状态 %s → %s" % (STATUSES[row["status"]], STATUSES[status]), iso(now)),
            )
        return True

    def set_priority(self, ticket_id, priority, actor):
        if priority not in PRIORITIES:
            return False
        with self._tx() as conn:
            row = conn.execute("SELECT priority, created_at FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
            if row is None or row["priority"] == priority:
                return False
            now = utcnow()
            due = datetime.fromisoformat(row["created_at"]) + timedelta(hours=PRIORITIES[priority][1])
            conn.execute(
                "UPDATE ticket SET priority = ?, updated_at = ?, due_at = ? WHERE id = ?",
                (priority, iso(now), iso(due), ticket_id),
            )
            conn.execute(
                "INSERT INTO ticket_log (ticket_id, kind, author, text, created_at) VALUES (?,?,?,?,?)",
                (ticket_id, "event", actor,
                 "优先级 %s → %s（SLA 重算为 %d 小时）" % (row["priority"], priority, PRIORITIES[priority][1]),
                 iso(now)),
            )
        return True

    def set_assignee(self, ticket_id, assignee, actor):
        with self._tx() as conn:
            row = conn.execute("SELECT assignee FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
            if row is None:
                return False
            assignee = (assignee or "").strip()[:40]
            if (row["assignee"] or "") == assignee:
                return False
            now = utcnow()
            conn.execute(
                "UPDATE ticket SET assignee = ?, updated_at = ? WHERE id = ?",
                (assignee, iso(now), ticket_id),
            )
            conn.execute(
                "INSERT INTO ticket_log (ticket_id, kind, author, text, created_at) VALUES (?,?,?,?,?)",
                (ticket_id, "event", actor,
                 "负责人 %s → %s" % (row["assignee"] or "未分配", assignee or "未分配"), iso(now)),
            )
        return True

    def add_comment(self, ticket_id, author, text):
        text = (text or "").strip()
        if not text:
            return False
        now = utcnow()
        with self._tx() as conn:
            exists = conn.execute("SELECT 1 FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
            if not exists:
                return False
            conn.execute(
                "INSERT INTO ticket_log (ticket_id, kind, author, text, created_at) VALUES (?,?,?,?,?)",
                (ticket_id, "comment", author, text[:5000], iso(now)),
            )
            conn.execute("UPDATE ticket SET updated_at = ? WHERE id = ?", (iso(now), ticket_id))
        return True

    def delete(self, ticket_id):
        with self._tx() as conn:
            cur = conn.execute("DELETE FROM ticket WHERE id = ?", (ticket_id,))
        return cur.rowcount > 0

    def assignees(self):
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT DISTINCT assignee FROM ticket WHERE assignee <> '' ORDER BY assignee"
            ).fetchall()
        return [r["assignee"] for r in rows]
