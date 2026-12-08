"""Small shared helpers used by state.py and the routers."""
import time
import uuid

from . import db


class Err(Exception):
    """Business-rule violation; carries an HTTP status for the API layer."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def now() -> float:
    return time.time()


def uid(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:12]


def meeting(mid: str):
    return db.q1("SELECT * FROM meetings WHERE id=?", (mid,))


def user(uid_: str):
    return db.q1("SELECT * FROM users WHERE id=?", (uid_,))


def clamp_page(deck_id: str, page: int) -> int:
    total = db.q1("SELECT COUNT(*) AS c FROM slides WHERE deck_id=?", (deck_id,))["c"]
    return max(1, min(total, page))
