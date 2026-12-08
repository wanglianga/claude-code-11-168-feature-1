"""Seed a demo meeting with the simulated 40-page suite.

Usage (from backend/, after starting the venv):
    .venv/bin/python scripts/seed_demo.py [--db PATH]

Prints the invite code. Participants join with it; a host session is created by
the browser flow (or the returned session cookie can be reused programmatically).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, state  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    db.connect(Path(args.db) if args.db else None, reset=False)
    res = state.create_meeting("演示会议 · 远程跟会")
    mid = res["meeting"]["id"]
    state.ensure_simulated_deck(mid)
    print("meetingId :", mid)
    print("inviteCode:", res["meeting"]["inviteCode"])
    print("hostSession:", res["session"])


if __name__ == "__main__":
    main()
