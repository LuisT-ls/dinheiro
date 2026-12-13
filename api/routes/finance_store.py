"""Atomic document operations shared by local and hosted financial workflows."""
import json

from fastapi import HTTPException
from google.cloud import firestore
from . import local_finance
from ..config import db


def atomic(local, operation):
    if local:
        with local_finance.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            def read(kind, key):
                if key is None:
                    return {row[0]: json.loads(row[1]) for row in conn.execute(
                        "SELECT id, payload FROM ledger WHERE kind=?", (kind,)
                    )}
                row = conn.execute("SELECT payload FROM ledger WHERE kind=? AND id=?", (kind, key)).fetchone()
                return json.loads(row[0]) if row else None

            def write(kind, key, data):
                if data is None:
                    conn.execute("DELETE FROM ledger WHERE kind=? AND id=?", (kind, key))
                    return
                conn.execute("INSERT INTO ledger VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                             (key, kind, json.dumps(data)))

            return operation(read, write)
    if db is None:
        raise HTTPException(503, "Firestore indisponível.")

    @firestore.transactional
    def run(transaction):
        def ref(kind, key):
            return db.collection(f"finance_{kind}").document(key)

        def read(kind, key):
            if key is None:
                return {doc.id: doc.to_dict() for doc in db.collection(f"finance_{kind}").stream(transaction=transaction)}
            return ref(kind, key).get(transaction=transaction).to_dict()

        def write(kind, key, data):
            if data is None:
                transaction.delete(ref(kind, key))
                return
            transaction.set(ref(kind, key), data)

        return operation(read, write)

    return run(db.transaction())
