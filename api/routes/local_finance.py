"""Persistent ledger for local development without Firebase credentials."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from secrets import token_hex

DATABASE = Path(__file__).resolve().parents[2] / ".local" / "finance.sqlite3"


@contextmanager
def connection():
    DATABASE.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS ledger (id TEXT PRIMARY KEY, kind TEXT, payload TEXT)")
        yield conn


COLLECTIONS = (
    "accounts", "entries", "plans", "budgets", "cards", "purchases",
    "invoices", "goals", "rules", "investments", "debts", "sinking_funds",
    "assistant_profile", "assistant_messages", "assistant_notes",
)


def read():
    result = {name: [] for name in COLLECTIONS}
    with connection() as conn:
        for identifier, kind, payload in conn.execute("SELECT id, kind, payload FROM ledger ORDER BY rowid"):
            if kind in result:
                result[kind].append({**json.loads(payload), "id": identifier})
    return result


def insert(kind, payload):
    identifier = token_hex(10)
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if kind == "entries":
            for account in {payload["account"], payload.get("destination", payload["account"])}:
                if not conn.execute(
                    "SELECT 1 FROM ledger WHERE kind='accounts' AND id=?", (account,)
                ).fetchone():
                    return None
        conn.execute("INSERT INTO ledger VALUES (?, ?, ?)", (identifier, kind, json.dumps(payload)))
    return {**payload, "id": identifier}


def manage_account(identifier, action, payload):
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM ledger WHERE kind='accounts' AND id=?", (identifier,)).fetchone():
            return False
        if action == "edit":
            conn.execute("UPDATE ledger SET payload=? WHERE id=?", (json.dumps(payload), identifier))
        else:
            conn.execute(
                """DELETE FROM ledger WHERE kind='entries' AND
                (json_extract(payload,'$.account')=? OR json_extract(payload,'$.destination')=?)""",
                (identifier, identifier),
            )
            if action == "delete":
                conn.execute(
                    """UPDATE ledger SET payload=json_set(payload,'$.account',NULL)
                    WHERE kind='cards' AND json_extract(payload,'$.account')=?""",
                    (identifier,),
                )
                conn.execute("DELETE FROM ledger WHERE id=?", (identifier,))
    return True
