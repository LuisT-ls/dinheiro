import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from api.routes import finance as api, local_finance
from api.routes.statement import parse_statement


class FinancePlanningTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(local_finance, "DATABASE", Path(tmp) / "ledger"))
        self.enterContext(patch.object(api, "local_enabled", return_value=True))
        self.account = api.create_account(api.Account(name="Conta", opening=0))["id"]

    def test_month_end_and_settlement(self):
        plan = api.Plan(description="Aluguel", category="Moradia", kind="fixo",
                        day="2026-01-31", amount=15000, months=3)
        key = api.create_plan(plan)["id"]
        rows = api.ledger()["plans"][0]["rows"]
        self.assertEqual([r["day"] for r in rows], ["2026-01-31", "2026-02-28", "2026-03-31"])
        changed = api.Plan(**{**plan.model_dump(), "day": "2026-02-20", "amount": 18000})
        api.revise_plan(key, 1, changed, following=True)
        payment = api.Settlement(account=self.account, day="2026-02-22")
        api.settle(key, 1, payment)
        with self.assertRaises(HTTPException):
            api.settle(key, 1, payment)
        ledger = api.ledger()
        self.assertEqual(len(ledger["entries"]), 1)
        self.assertEqual(ledger["entries"][0]["amount"], 18000)
        self.assertEqual(ledger["plans"][0]["rows"][2]["day"], "2026-03-20")

    def test_reimport_edit_archive_and_budget(self):
        csv = "data;descrição;valor\n20/02/2026;Café;-10,50"
        row = api.ImportedEntry(account=self.account, **parse_statement(csv, False)[0])
        self.assertEqual(row.amount, 1050)
        self.assertEqual(api.import_entries([row])["count"], 1)
        entry = api.ledger()["entries"][0]
        api.update_entry(entry["id"], api.Entry(**{**entry, "category": "Lazer", "amount": 1200}))
        self.assertEqual(api.import_entries([row])["count"], 0)
        api.edit_account(self.account, api.Account(name="Conta", opening=0, archived=True))
        with self.assertRaises(HTTPException):
            api.create_entry(row)
        self.assertEqual(api.ledger()["entries"][0]["category"], "Lazer")
        for amount in (4000, 5000):
            api.set_budget(api.Budget(category="Lazer", month="2026-02", amount=amount))
        self.assertEqual([b["amount"] for b in api.ledger()["budgets"]], [5000])

    def test_ofx(self):
        ofx = "<STMTTRN><DTPOSTED>20260301120000<TRNAMT>-2.45<FITID>ABC<NAME>Mercado</STMTTRN>"
        row, = parse_statement(ofx, True)
        self.assertEqual((row["amount"], row["day"], row["reference"]), (245, "2026-03-01", "ABC"))

    def test_two_estimated_receipts_and_actual_payment(self):
        first = api.Plan(description="Primeiro pagamento", kind="entrada", day="2026-01-05",
                         amount=100000, months=3, estimated=True, account=self.account)
        second = api.Plan(**{**first.model_dump(), "description": "Segundo pagamento", "day": "2026-01-20",
                            "amount": 120000})
        pair = api.ReceiptPair(request_id="204fd20c-c4b7-4699-b331-66519f7dec9c", first=first, second=second)
        keys = api.create_receipts(pair)["ids"]
        api.create_receipts(pair)
        data = api.ledger()
        self.assertEqual(len(data["plans"]), 2)
        self.assertFalse(data["entries"])
        api.settle(keys[0], 0, api.PlanSettlement(account=self.account, day="2026-01-07", amount=105000))
        data = api.ledger()
        self.assertEqual(data["entries"][0]["amount"], 105000)
        self.assertEqual(data["entries"][0]["day"], "2026-01-07")
        row = next(p for p in data["plans"] if p["id"] == keys[0])["rows"]
        self.assertEqual(row[0]["day"], "2026-01-05")
        self.assertEqual(row[0]["settled_day"], "2026-01-07")
        self.assertEqual(row[1]["day"], "2026-02-05")
        self.assertEqual(row[1]["amount"], 100000)
        with self.assertRaises(HTTPException):
            api.settle(keys[0], 0, api.PlanSettlement(account=self.account, day="2026-01-07", amount=105000))
