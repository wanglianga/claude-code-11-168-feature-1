"""SQLite persistence layer.

One stdlib-sqlite connection (WAL) behind a re-entrant lock. The service runs as a
single uvicorn worker, so every state-machine transaction is serialized — this is
what makes "exactly one effective controller" and two-party handover race-free.
"""
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "meeting.db"
_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  invite_code TEXT NOT NULL UNIQUE,
  host_id TEXT NOT NULL,
  current_deck_id TEXT,
  shared_page INTEGER NOT NULL DEFAULT 1,
  share_rev INTEGER NOT NULL DEFAULT 0,
  control_kind TEXT NOT NULL DEFAULT 'HOST',
  control_user_id TEXT,
  handover_from TEXT,
  handover_to TEXT,
  host_connected INTEGER NOT NULL DEFAULT 1,
  control_alert INTEGER NOT NULL DEFAULT 0,
  host_paused_until REAL NOT NULL DEFAULT 0,
  pinned_deck_id TEXT,
  pinned_page INTEGER,
  pinned_x REAL,
  pinned_y REAL,
  ended INTEGER NOT NULL DEFAULT 0,
  ended_at REAL,
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  status TEXT NOT NULL,
  online INTEGER NOT NULL DEFAULT 0,
  last_seen REAL NOT NULL DEFAULT 0,
  joined_at REAL NOT NULL,
  admitted_at REAL,
  removed_at REAL,
  removed_was TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_meeting ON users(meeting_id);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_meeting ON sessions(meeting_id);

CREATE TABLE IF NOT EXISTS decks (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  from_transport INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL,
  uploading_user TEXT,
  created_at REAL NOT NULL,
  activated_at REAL
);

CREATE TABLE IF NOT EXISTS slides (
  id TEXT PRIMARY KEY,
  deck_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  kind TEXT NOT NULL,
  content BLOB NOT NULL,
  mime TEXT NOT NULL,
  width INTEGER NOT NULL,
  height INTEGER NOT NULL,
  title TEXT,
  text TEXT,
  UNIQUE(deck_id, page)
);
CREATE INDEX IF NOT EXISTS idx_slides_deck ON slides(deck_id, page);

CREATE TABLE IF NOT EXISTS markers (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  deck_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  note TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_markers_user ON markers(meeting_id, user_id);

CREATE TABLE IF NOT EXISTS handovers (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  from_user_id TEXT NOT NULL,
  to_user_id TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  resolved_at REAL
);

CREATE TABLE IF NOT EXISTS transfers (
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  deck_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  loaded_pages TEXT NOT NULL,
  ready INTEGER NOT NULL DEFAULT 0,
  queue TEXT NOT NULL DEFAULT '[]',
  cancelled INTEGER NOT NULL DEFAULT 0,
  paused_until REAL NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL,
  PRIMARY KEY (meeting_id, user_id, deck_id)
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- ============================================================ breakout rooms
CREATE TABLE IF NOT EXISTS breakout_rooms (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL,                 -- OPEN / SEALED / CLOSED / REVOKED
  leader_user_id TEXT,                  -- current effective leader (HOST-appointed)
  created_at REAL NOT NULL,
  sealed_at REAL,                       -- host ended breakout: new writes refused
  closed_at REAL,                       -- all members returned to main
  revoked_at REAL,                      -- host dissolved the room (facts retained)
  close_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_rooms_meeting ON breakout_rooms(meeting_id);

-- One row per (room, invited user). membership is the ONLY authority on where a
-- user currently belongs: exactly one row per user has status MEMBER at a time.
-- PENDING rows do not count as membership, so an unconfirmed invite keeps the
-- user's old room ownership intact.
CREATE TABLE IF NOT EXISTS room_membership (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  status TEXT NOT NULL,                -- PENDING / MEMBER / LEFT
  invited_at REAL NOT NULL,
  confirmed_at REAL,
  left_at REAL
);
CREATE INDEX IF NOT EXISTS idx_membership_room ON room_membership(room_id);
CREATE INDEX IF NOT EXISTS idx_membership_user ON room_membership(user_id);

-- Leadership provenance. Every effective leader is grounded in a HOST action;
-- a deputy is never promoted by peers, so no member can seize finalization.
CREATE TABLE IF NOT EXISTS room_leadership (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,                  -- LEADER / DEPUTY
  granted_by TEXT NOT NULL,            -- host user id (source of the authority)
  status TEXT NOT NULL,                -- ACTIVE / SUPERSEDED / REVOKED
  created_at REAL NOT NULL,
  ended_at REAL
);
CREATE INDEX IF NOT EXISTS idx_lead_room ON room_leadership(room_id);

-- The room's private discussion board. A write is a stable, idempotent
-- client-chosen op (client_op_id unique per room+author). Its lifecycle:
--   ACCEPTED (server durably took it, receipt may still be in flight)
--   -> SUCCEEDED (confirmed) / FAILED (terminal, reason retained).
-- Re-posting the same op id never duplicates a single line.
CREATE TABLE IF NOT EXISTS board_writes (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  author_id TEXT NOT NULL,
  client_op_id TEXT NOT NULL,
  content TEXT NOT NULL,
  op_status TEXT NOT NULL,             -- ACCEPTED / SUCCEEDED / FAILED
  fail_reason TEXT,
  created_room_status TEXT NOT NULL,   -- room status captured at accept time
  created_at REAL NOT NULL,
  resolved_at REAL,
  UNIQUE(room_id, author_id, client_op_id)
);
CREATE INDEX IF NOT EXISTS idx_board_room ON board_writes(room_id);

-- Leader picks board lines into a working summary. Each citation carries an
-- explicit publish decision; an unpublished (rejected) line stays a
-- room-restricted record and is NEVER exposed to the main hall.
CREATE TABLE IF NOT EXISTS summary_items (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL,
  write_id TEXT,
  text TEXT NOT NULL,
  publish INTEGER NOT NULL DEFAULT 0,  -- 1 = leader approved release to main hall
  decided_by TEXT,
  decided_at REAL,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_summary_room ON summary_items(room_id);

-- Deliverables handed back to the main hall. DRAFT at seal time; a later
-- SUPPLEMENT carries an explicit diff vs the draft. Nothing is marked complete
-- in advance: pending_accepted > 0 means "still awaiting late verification".
CREATE TABLE IF NOT EXISTS room_deliverables (
  id TEXT PRIMARY KEY,
  room_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  kind TEXT NOT NULL,                  -- DRAFT / SUPPLEMENT
  seq INTEGER NOT NULL,
  status TEXT NOT NULL,               -- ISSUED / SUPERSEDED
  pending_accepted INTEGER NOT NULL DEFAULT 0,
  failed_count INTEGER NOT NULL DEFAULT 0,
  diff_added TEXT NOT NULL DEFAULT '[]',   -- summary item ids added vs prior
  diff_write_ids TEXT NOT NULL DEFAULT '[]', -- board write ids newly included
  item_ids TEXT NOT NULL DEFAULT '[]',      -- FROZEN summary items in this artifact
  note TEXT,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deliv_meeting ON room_deliverables(meeting_id);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Idempotent additive migrations for databases created before a column
    existed. CREATE TABLE IF NOT EXISTS cannot add columns to an old table, so
    persistent volumes (and long-lived dev DBs) are upgraded in place here."""
    want = {
        "room_deliverables": {
            "item_ids": "TEXT NOT NULL DEFAULT '[]'",
        },
    }
    for table, cols in want.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if not existing:
            continue  # table does not exist yet; SCHEMA creation will include the columns
        for name, decl in cols.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def connect(path: Path | None = None, reset: bool = False) -> None:
    global _conn, DB_PATH
    if path is not None:
        DB_PATH = Path(path)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)
    _migrate(_conn)
    if reset:
        for table in ("room_deliverables", "summary_items", "board_writes",
                      "room_leadership", "room_membership", "breakout_rooms",
                      "markers", "handovers", "transfers", "slides", "decks",
                      "sessions", "users", "meetings", "meta"):
            _conn.execute(f"DELETE FROM {table}")
        _conn.commit()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def q(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        cur = _conn.execute(sql, params)  # type: ignore[union-attr]
        rows = cur.fetchall()
        cur.close()
        return rows


def q1(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: tuple = ()) -> None:
    with _lock:
        _conn.execute(sql, params)  # type: ignore[union-attr]


def exmany(sql: str, seq: list[tuple]) -> None:
    with _lock:
        _conn.executemany(sql, seq)  # type: ignore[union-attr]


def commit() -> None:
    with _lock:
        _conn.commit()  # type: ignore[union-attr]
