"""SQLite 存储：会话、消息、回复草稿。"""
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any

from .config import DATA_DIR

DB_FILE = DATA_DIR / "app.db"
_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def init_db() -> None:
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(str(DB_FILE), check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                chat_id TEXT PRIMARY KEY,
                name TEXT DEFAULT '',
                chat_type TEXT DEFAULT '',
                external INTEGER DEFAULT 0,
                enabled INTEGER DEFAULT 1,
                last_message_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS messages (
                message_id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                chat_name TEXT DEFAULT '',
                sender_id TEXT DEFAULT '',
                sender_name TEXT DEFAULT '',
                sender_type TEXT DEFAULT '',
                msg_type TEXT DEFAULT '',
                content TEXT DEFAULT '',
                create_time TEXT DEFAULT '',
                create_ts REAL DEFAULT 0,
                status TEXT DEFAULT 'pending',
                notified INTEGER DEFAULT 0,
                created_at TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(create_ts DESC);
            CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, create_ts DESC);
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT NOT NULL,
                workdir TEXT DEFAULT '',
                prompt TEXT DEFAULT '',
                database_id TEXT DEFAULT '',
                allow_db INTEGER DEFAULT 1,
                allow_code INTEGER DEFAULT 0,
                text TEXT DEFAULT '',
                trace TEXT DEFAULT '[]',
                llm_model TEXT DEFAULT '',
                auto INTEGER DEFAULT 0,
                created_at TEXT DEFAULT '',
                sent_at TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_drafts_message ON drafts(message_id, id DESC);
            """
        )
        # 兼容旧库：补充 auto 字段（自动介入生成的草稿）
        draft_cols = {row[1] for row in _conn.execute("PRAGMA table_info(drafts)").fetchall()}
        if "auto" not in draft_cols:
            _conn.execute("ALTER TABLE drafts ADD COLUMN auto INTEGER DEFAULT 0")
        _conn.commit()


def _query(sql: str, params: tuple = ()) -> list[dict]:
    with _lock:
        cur = _conn.execute(sql, params)
        return [dict(row) for row in cur.fetchall()]


def _exec(sql: str, params: tuple = ()) -> None:
    with _lock:
        _conn.execute(sql, params)
        _conn.commit()


# ---------------- 会话 ----------------

def upsert_chat(chat: dict) -> None:
    existing = _query("SELECT * FROM chats WHERE chat_id=?", (chat["chat_id"],))
    if existing:
        _exec(
            "UPDATE chats SET name=?, chat_type=?, external=?, updated_at=? WHERE chat_id=?",
            (
                chat.get("name") or existing[0]["name"],
                chat.get("chat_type") or existing[0]["chat_type"],
                int(bool(chat.get("external"))) if chat.get("external") is not None else existing[0]["external"],
                now_iso(),
                chat["chat_id"],
            ),
        )
    else:
        _exec(
            "INSERT INTO chats(chat_id, name, chat_type, external, enabled, last_message_at, updated_at) "
            "VALUES(?,?,?,?,1,'',?)",
            (
                chat["chat_id"],
                chat.get("name") or "",
                chat.get("chat_type") or "",
                int(bool(chat.get("external"))),
                now_iso(),
            ),
        )


def list_chats() -> list[dict]:
    return _query("SELECT * FROM chats ORDER BY (last_message_at='') ASC, last_message_at DESC, name ASC")


def get_chat(chat_id: str) -> dict | None:
    rows = _query("SELECT * FROM chats WHERE chat_id=?", (chat_id,))
    return rows[0] if rows else None


def set_chat_enabled(chat_id: str, enabled: bool) -> None:
    # 会话不存在时先占位，等待同步补全名称
    if not get_chat(chat_id):
        upsert_chat({"chat_id": chat_id, "name": "", "chat_type": ""})
    _exec("UPDATE chats SET enabled=?, updated_at=? WHERE chat_id=?", (int(enabled), now_iso(), chat_id))


def set_all_chats_enabled(enabled: bool, chat_type: str | None = None) -> int:
    with _lock:
        if chat_type:
            cur = _conn.execute(
                "UPDATE chats SET enabled=?, updated_at=? WHERE chat_type=?", (int(enabled), now_iso(), chat_type)
            )
        else:
            cur = _conn.execute("UPDATE chats SET enabled=?, updated_at=?", (int(enabled), now_iso()))
        _conn.commit()
        return cur.rowcount


# ---------------- 消息 ----------------

def message_exists(message_id: str) -> bool:
    return bool(_query("SELECT 1 AS x FROM messages WHERE message_id=?", (message_id,)))


def insert_message(msg: dict) -> None:
    _exec(
        "INSERT OR IGNORE INTO messages(message_id, chat_id, chat_name, sender_id, sender_name, sender_type, "
        "msg_type, content, create_time, create_ts, status, notified, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            msg["message_id"],
            msg["chat_id"],
            msg.get("chat_name", ""),
            msg.get("sender_id", ""),
            msg.get("sender_name", ""),
            msg.get("sender_type", ""),
            msg.get("msg_type", ""),
            msg.get("content", ""),
            msg.get("create_time", ""),
            float(msg.get("create_ts") or 0),
            msg.get("status", "pending"),
            int(msg.get("notified", 0)),
            now_iso(),
        ),
    )


def touch_chat_last_message(chat_id: str, create_time: str, chat_name: str = "") -> None:
    if not get_chat(chat_id):
        upsert_chat({"chat_id": chat_id, "name": chat_name, "chat_type": ""})
    _exec(
        "UPDATE chats SET last_message_at=CASE WHEN last_message_at='' OR last_message_at<? THEN ? ELSE last_message_at END, "
        "name=CASE WHEN name='' THEN ? ELSE name END WHERE chat_id=?",
        (create_time, create_time, chat_name, chat_id),
    )


def get_message(message_id: str) -> dict | None:
    rows = _query("SELECT * FROM messages WHERE message_id=?", (message_id,))
    return rows[0] if rows else None


def list_messages(status: str = "", chat_id: str = "", keyword: str = "", limit: int = 100, offset: int = 0) -> list[dict]:
    sql = (
        "SELECT m.*, COALESCE(NULLIF(c.name,''), m.chat_name) AS display_chat_name, "
        "COALESCE(c.chat_type,'') AS chat_type, COALESCE(c.enabled,1) AS chat_enabled "
        "FROM messages m LEFT JOIN chats c ON c.chat_id=m.chat_id WHERE m.notified=1"
    )
    params: list[Any] = []
    if status:
        sql += " AND m.status=?"
        params.append(status)
    if chat_id:
        sql += " AND m.chat_id=?"
        params.append(chat_id)
    if keyword:
        sql += " AND (m.content LIKE ? OR m.sender_name LIKE ? OR COALESCE(c.name,'') LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    sql += " ORDER BY m.create_ts DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    return _query(sql, tuple(params))


def count_messages(status: str = "", today_only: bool = False) -> int:
    sql = "SELECT COUNT(*) AS n FROM messages WHERE notified=1"
    params: list[Any] = []
    if status:
        sql += " AND status=?"
        params.append(status)
    if today_only:
        day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        sql += " AND create_ts>=?"
        params.append(day_start)
    rows = _query(sql, tuple(params))
    return int(rows[0]["n"]) if rows else 0


def set_message_status(message_id: str, status: str) -> None:
    _exec("UPDATE messages SET status=? WHERE message_id=?", (status, message_id))


def set_message_notified(message_id: str, notified: bool) -> None:
    _exec("UPDATE messages SET notified=? WHERE message_id=?", (int(notified), message_id))


def recent_pending(limit: int = 20) -> list[dict]:
    return list_messages(status="pending", limit=limit)


# ---------------- 草稿 ----------------

def insert_draft(draft: dict) -> int:
    with _lock:
        cur = _conn.execute(
            "INSERT INTO drafts(message_id, workdir, prompt, database_id, allow_db, allow_code, text, trace, llm_model, auto, created_at, sent_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                draft["message_id"],
                draft.get("workdir", ""),
                draft.get("prompt", ""),
                draft.get("database_id", ""),
                int(draft.get("allow_db", 0)),
                int(draft.get("allow_code", 0)),
                draft.get("text", ""),
                draft.get("trace", "[]"),
                draft.get("llm_model", ""),
                int(draft.get("auto", 0)),
                now_iso(),
                "",
            ),
        )
        _conn.commit()
        return int(cur.lastrowid)


def list_drafts(message_id: str) -> list[dict]:
    return _query("SELECT * FROM drafts WHERE message_id=? ORDER BY id DESC", (message_id,))


def get_draft(draft_id: int) -> dict | None:
    rows = _query("SELECT * FROM drafts WHERE id=?", (draft_id,))
    return rows[0] if rows else None


def mark_draft_sent(draft_id: int, text: str) -> None:
    _exec("UPDATE drafts SET text=?, sent_at=? WHERE id=?", (text, now_iso(), draft_id))
