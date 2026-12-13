import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from api.routes import cards, finance, local_finance


class CreditTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(local_finance, "DATABASE", Path(root) / "ledger"))
        for module in (finance, cards):
            self.enterContext(patch.object(module, "local_enabled", return_value=True))
        self.card = cards.create_card(cards.Card(name="Teste", limit=20000, closing=28, due=5))["id"]
        self.account = finance.create_account(finance.Account(name="Banco", opening=50000))["id"]
        self.purchase = cards.Purchase(request_id="33e1ffda-ce69-4c1f-999b-bfaf634bca54", day="2025-12-29",
                                       description="Compra", category="Casa", kind="variável", amount=10001, installments=3)

    def test_cycle_split_retry_and_pay(self):
        for _ in range(2):
            cards.purchase(self.card, self.purchase)
        data = finance.ledger()
        self.assertEqual(len(data["purchases"]), 1)
        self.assertEqual(data["entries"], [])
        bills = sorted(data["invoices"], key=lambda b: b["closing"])
        self.assertEqual([b["amount"] for b in bills], [3334, 3334, 3333])
        self.assertEqual(bills[0]["due"], "2026-02-05")
        payment = cards.Payment(day="2026-02-05", account=self.account, amount=3334)
        cards.pay(self.card, bills[0]["id"], payment)
        with self.assertRaises(HTTPException):
            cards.pay(self.card, bills[0]["id"], payment)
        data = finance.ledger()
        self.assertEqual(data["cards"][0]["used"], 6667)
        self.assertEqual([(e["account"], e["amount"]) for e in data["entries"]], [(self.account, 3334)])

    def test_over_limit_is_atomic(self):
        with self.assertRaises(HTTPException):
            cards.purchase(self.card, self.purchase.model_copy(update={"amount": 20001}))
        data = finance.ledger()
        self.assertFalse(data["invoices"])
        self.assertEqual(data["cards"][0]["used"], 0)


    def test_link_existing_card_and_delete_account(self):
        cards.purchase(self.card, self.purchase)
        cards.link_account(self.card, cards.CardAccount(account=self.account))
        data = finance.ledger()
        self.assertEqual(data["cards"][0]["account"], self.account)
        self.assertEqual(data["cards"][0]["used"], self.purchase.amount)
        self.assertEqual(len(data["invoices"]), 3)
        finance.edit_account(self.account, finance.Account(name="Banco", opening=50000, archived=True))
        # Saving the existing association remains valid for an archived account.
        cards.link_account(self.card, cards.CardAccount(account=self.account))
        cards.link_account(self.card, cards.CardAccount())
        with self.assertRaises(HTTPException):
            cards.link_account(self.card, cards.CardAccount(account=self.account))
        finance.edit_account(self.account, finance.Account(name="Banco", opening=50000))
        cards.link_account(self.card, cards.CardAccount(account=self.account))
        finance.delete_account(self.account)
        data = finance.ledger()
        self.assertIsNone(data["cards"][0]["account"])
        self.assertEqual(len(data["purchases"]), 1)
        self.assertEqual(len(data["invoices"]), 3)

    def test_new_link_requires_existing_account(self):
        with self.assertRaises(HTTPException):
            cards.create_card(cards.Card(name="Vinculado", limit=10000, closing=20, due=28, account="x"*20))
        self.assertEqual(len(finance.ledger()["cards"]), 1)
        key = cards.create_card(cards.Card(name="Vinculado", limit=10000, closing=20, due=28,
                                          account=self.account))["id"]
        linked = next(c for c in finance.ledger()["cards"] if c["id"] == key)
        self.assertEqual(linked["account"], self.account)

    def test_fixed_credit_plan_settles_once_without_bank_debit(self):
        plan = finance.Plan(description="Internet", category="Casa", kind="fixo", day="2026-01-10",
                            amount=10000, months=3, method="credit", card=self.card)
        key = finance.create_plan(plan)["id"]
        rows = finance.ledger()["plans"][0]["rows"]
        self.assertTrue(all(row["card"] == self.card and row["method"] == "credit" for row in rows))
        payment = finance.PlanSettlement(method="credit", card=self.card, day="2026-01-10")
        finance.settle(key, 0, payment)
        data = finance.ledger()
        self.assertEqual(data["entries"], [])
        self.assertEqual(data["cards"][0]["used"], 10000)
        self.assertEqual(data["purchases"][0]["kind"], "fixo")
        self.assertEqual(data["invoices"][0]["amount"], 10000)
        self.assertTrue(data["plans"][0]["rows"][0]["settled"])
        with self.assertRaises(HTTPException):
            finance.settle(key, 0, payment)
        self.assertEqual(len(finance.ledger()["purchases"]), 1)

    def test_failed_credit_settlement_keeps_plan_pending(self):
        key = finance.create_plan(finance.Plan(description="Mensalidade", kind="fixo", day="2026-01-10",
                                               amount=30000, method="credit", card=self.card))["id"]
        with self.assertRaises(HTTPException):
            finance.settle(key, 0, finance.PlanSettlement(method="credit", card=self.card, day="2026-01-10"))
        data = finance.ledger()
        self.assertNotIn("settled", data["plans"][0]["rows"][0])
        self.assertFalse(data["purchases"])
        self.assertEqual(data["cards"][0]["used"], 0)
        finance.revise_plan(key, 0, finance.Plan(description="Mensalidade", kind="fixo", day="2026-01-10",
                                                amount=30000, method="debit", account=self.account))
        finance.settle(key, 0, finance.PlanSettlement(account=self.account, day="2026-01-10"))
        data = finance.ledger()
        self.assertEqual(data["entries"][0]["amount"], 30000)
        self.assertEqual(data["entries"][0]["account"], self.account)
        self.assertFalse(data["purchases"])

    def expense_edit(self, source, method, **changes):
        values = dict(source=source, method=method, account=self.account, card=self.card,
                      description="Internet", category="Casa", kind="fixo", day="2026-01-10",
                      amount=10001, installments=1)
        return cards.ExpenseEdit(**{**values, **changes})

    def test_switch_bank_credit_and_back(self):
        key = finance.create_entry(finance.Entry(account=self.account, description="Internet", category="Casa",
                                                kind="fixo", day="2026-01-10", amount=10001))["id"]
        cards.edit_expense(key, self.expense_edit("entries", "credit", installments=3))
        data = finance.ledger()
        self.assertFalse(data["entries"])
        self.assertEqual(data["cards"][0]["used"], 10001)
        self.assertEqual(sum(b["amount"] for b in data["invoices"]), 10001)
        cards.edit_expense(key, self.expense_edit("purchases", "credit", amount=9000, installments=2))
        data = finance.ledger()
        self.assertEqual(data["cards"][0]["used"], 9000)
        self.assertEqual([b["amount"] for b in data["invoices"]], [4500, 4500])
        cards.edit_expense(key, self.expense_edit("purchases", "debit", amount=9000))
        data = finance.ledger()
        self.assertFalse(data["purchases"])
        self.assertFalse(data["invoices"])
        self.assertEqual(data["cards"][0]["used"], 0)
        self.assertEqual(data["entries"][0]["amount"], 9000)

    def test_conversion_failure_preserves_previous_state(self):
        key = cards.purchase(self.card, self.purchase)["id"]
        before = finance.ledger()
        with self.assertRaises(HTTPException):
            cards.edit_expense(key, self.expense_edit("purchases", "credit", amount=50000))
        self.assertEqual(finance.ledger(), before)
        bill = before["invoices"][0]
        cards.pay(self.card, bill["id"], cards.Payment(day="2026-02-05", account=self.account, amount=bill["amount"]))
        before = finance.ledger()
        with self.assertRaises(HTTPException):
            cards.edit_expense(key, self.expense_edit("purchases", "debit"))
        self.assertEqual(finance.ledger(), before)

    def test_move_to_another_card_and_sync_settled_plan(self):
        plan = finance.Plan(description="Internet", kind="fixo", day="2026-01-10", amount=10001,
                            method="credit", card=self.card)
        plan_id = finance.create_plan(plan)["id"]
        finance.settle(plan_id, 0, finance.PlanSettlement(method="credit", card=self.card, day="2026-01-10"))
        key = finance.ledger()["purchases"][0]["id"]
        other = cards.create_card(cards.Card(name="Outro", limit=50000, closing=20, due=28))["id"]
        cards.edit_expense(key, self.expense_edit("purchases", "credit", card=other))
        data = finance.ledger()
        self.assertEqual({c["id"]: c["used"] for c in data["cards"]}, {self.card: 0, other: 10001})
        self.assertEqual(data["plans"][0]["rows"][0]["card"], other)
        cards.edit_expense(key, self.expense_edit("purchases", "debit"))
        data = finance.ledger()
        self.assertEqual(data["plans"][0]["rows"][0]["method"], "debit")
        self.assertEqual(data["plans"][0]["rows"][0]["settled"], data["entries"][0]["id"])

    def test_reimport_after_switch_does_not_duplicate(self):
        item = finance.ImportedEntry(reference="bank-reference", account=self.account,
                                     description="Compra", kind="variável", day="2026-01-10", amount=10001)
        finance.import_entries([item])
        key = finance.ledger()["entries"][0]["id"]
        cards.edit_expense(key, self.expense_edit("entries", "credit"))
        self.assertEqual(finance.import_entries([item]), {"count": 0})
        self.assertFalse(finance.ledger()["entries"])
