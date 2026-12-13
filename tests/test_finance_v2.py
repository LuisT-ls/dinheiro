import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from api.routes import cards, finance, local_finance
from api.routes.statement import parse_statement
from api.services.gemini_service import _fallback_parse_finance_entry


class FinanceV2Tests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(local_finance, "DATABASE", Path(root) / "ledger"))
        for module in (finance, cards):
            self.enterContext(patch.object(module, "local_enabled", return_value=True))
        self.checking = finance.create_account(
            finance.Account(name="Nubank", opening=100000, type="checking")
        )["id"]
        self.savings = finance.create_account(
            finance.Account(name="Reserva", opening=500000, type="savings")
        )["id"]
        self.card = cards.create_card(
            cards.Card(name="Inter Black", limit=500000, closing=25, due=5, account=self.checking)
        )["id"]

    def test_delete_entry_and_purchase_reverts_settled_plans(self):
        # Debit plan settle -> delete entry -> plan becomes pending again
        p1 = finance.create_plan(
            finance.Plan(description="Luz", category="Moradia", kind="fixo", day="2026-03-10", amount=20000, account=self.checking)
        )["id"]
        finance.settle(p1, 0, finance.PlanSettlement(account=self.checking, day="2026-03-10", amount=23500))
        data = finance.ledger()
        self.assertEqual(data["entries"][0]["amount"], 23500)
        entry_id = data["entries"][0]["id"]
        finance.delete_entry(entry_id)
        data = finance.ledger()
        self.assertEqual(data["entries"], [])
        self.assertNotIn("settled", data["plans"][0]["rows"][0])

        # Credit plan settle with real amount -> unsettle -> card limit restored
        p2 = finance.create_plan(
            finance.Plan(description="Internet", category="Moradia", kind="fixo", day="2026-03-15", amount=10000, method="credit", card=self.card)
        )["id"]
        finance.settle(p2, 0, finance.PlanSettlement(method="credit", card=self.card, day="2026-03-15", amount=11500))
        data = finance.ledger()
        self.assertEqual(data["cards"][0]["used"], 11500)
        finance.unsettle(p2, 0)
        data = finance.ledger()
        self.assertEqual(data["cards"][0]["used"], 0)
        self.assertEqual(data["purchases"], [])
        self.assertEqual(data["invoices"], [])

    def test_card_edit_delete_and_invoice_unpay(self):
        purchase_id = cards.purchase(
            self.card,
            cards.Purchase(
                request_id="11111111-1111-1111-1111-111111111111",
                description="Notebook",
                category="Compras",
                kind="variável",
                day="2026-01-10",
                amount=300000,
                installments=3,
                tags=["trabalho", "#trabalho"],
                scope="profissional",
            ),
        )["id"]
        data = finance.ledger()
        self.assertEqual(data["purchases"][0]["tags"], ["trabalho"])
        self.assertEqual(data["purchases"][0]["scope"], "profissional")

        # Cannot lower limit below used
        with self.assertRaises(HTTPException):
            cards.update_card(self.card, cards.Card(name="Inter", limit=100000, closing=25, due=5))
        cards.update_card(self.card, cards.Card(name="Inter Prime", limit=600000, closing=25, due=5, account=self.checking))
        self.assertEqual(finance.ledger()["cards"][0]["name"], "Inter Prime")

        # Pay first invoice, then verify purchase deletion is blocked
        bills = sorted(finance.ledger()["invoices"], key=lambda b: b["closing"])
        cards.pay(self.card, bills[0]["id"], cards.Payment(account=self.checking, day="2026-02-05", amount=bills[0]["amount"]))
        with self.assertRaises(HTTPException):
            cards.delete_purchase(purchase_id)

        # Cannot directly delete invoice payment entry
        pay_entry = finance.ledger()["entries"][0]
        with self.assertRaises(HTTPException):
            finance.delete_entry(pay_entry["id"])

        # Unpay invoice -> restores used limit and removes bank entry
        cards.unpay(self.card, bills[0]["id"])
        data = finance.ledger()
        self.assertEqual(data["entries"], [])
        self.assertEqual(data["cards"][0]["used"], 300000)

        # Now purchase can be deleted cleanly
        cards.delete_purchase(purchase_id)
        data = finance.ledger()
        self.assertEqual(data["purchases"], [])
        self.assertEqual(data["invoices"], [])
        self.assertEqual(data["cards"][0]["used"], 0)

        # Delete card
        cards.delete_card(self.card)
        self.assertEqual(finance.ledger()["cards"], [])

    def test_delete_plan_occurrences(self):
        plan_id = finance.create_plan(
            finance.Plan(description="Streaming", category="Assinaturas", kind="fixo", day="2026-01-10", amount=4990, months=4, account=self.checking)
        )["id"]
        finance.delete_plan_occurrence(plan_id, 2, following=True)
        rows = finance.ledger()["plans"][0]["rows"]
        self.assertEqual(len(rows), 2)
        finance.delete_plan_occurrence(plan_id, 0, following=True)
        self.assertEqual(finance.ledger()["plans"], [])

    def test_budgets_delete_and_copy(self):
        b1 = finance.set_budget(finance.Budget(category="Alimentação", month="2026-01", amount=150000))["id"]
        finance.set_budget(finance.Budget(category="Lazer", month="2026-01", amount=50000))
        res = finance.copy_budgets(finance.BudgetCopy(source_month="2026-01", target_month="2026-02"))
        self.assertEqual(res["count"], 2)
        # Re-copy without overwrite skips existing
        res2 = finance.copy_budgets(finance.BudgetCopy(source_month="2026-01", target_month="2026-02"))
        self.assertEqual(res2["count"], 0)
        finance.delete_budget(b1)
        self.assertEqual(len(finance.ledger()["budgets"]), 3)

    def test_reconcile_account(self):
        res0 = finance.reconcile_account(self.checking, finance.ReconcileAccount(target_balance=100000, day="2026-03-01"))
        self.assertFalse(res0["adjusted"])
        res1 = finance.reconcile_account(self.checking, finance.ReconcileAccount(target_balance=95000, day="2026-03-01"))
        self.assertTrue(res1["adjusted"])
        self.assertEqual(res1["diff"], -5000)
        self.assertEqual(finance.ledger()["entries"][0]["kind"], "variável")
        self.assertEqual(finance.ledger()["entries"][0]["amount"], 5000)

    def test_bulk_update_and_delete(self):
        e1 = finance.create_entry(finance.Entry(account=self.checking, description="Cafe", kind="variável", day="2026-03-01", amount=1200))["id"]
        e2 = finance.create_entry(finance.Entry(account=self.checking, description="Padaria", kind="variável", day="2026-03-02", amount=1800))["id"]
        p1 = cards.purchase(self.card, cards.Purchase(request_id="22222222-2222-2222-2222-222222222222", description="Uber", category="Sem categoria", kind="variável", day="2026-03-02", amount=2500, installments=1))["id"]

        res = finance.bulk_entries(finance.BulkEntryAction(
            ids=[e1, e2, p1],
            sources={p1: "purchases"},
            action="update",
            category="Alimentação",
            scope="profissional",
            add_tags=["reembolso"],
        ))
        self.assertEqual(res["count"], 3)
        data = finance.ledger()
        self.assertTrue(all(e["category"] == "Alimentação" and e["tags"] == ["reembolso"] for e in data["entries"]))
        self.assertEqual(data["purchases"][0]["category"], "Alimentação")

        del_res = finance.bulk_entries(finance.BulkEntryAction(ids=[e1, p1], sources={p1: "purchases"}, action="delete"))
        self.assertEqual(del_res["count"], 2)
        self.assertEqual(len(finance.ledger()["entries"]), 1)
        self.assertEqual(len(finance.ledger()["purchases"]), 0)

    def test_goals_crud_and_transfer(self):
        goal = finance.create_goal(finance.Goal(name="Reserva", target=1000000, current=200000, account=self.savings))
        updated = finance.contribute_goal(
            goal["id"],
            finance.GoalContribution(amount=50000, day="2026-03-05", from_account=self.checking, record_transfer=True),
        )
        self.assertEqual(updated["current"], 250000)
        data = finance.ledger()
        self.assertEqual(len(data["entries"]), 1)
        self.assertEqual(data["entries"][0]["kind"], "transferência")
        self.assertEqual(data["entries"][0]["destination"], self.savings)
        finance.delete_goal(goal["id"])
        self.assertEqual(finance.ledger()["goals"], [])

    def test_rules_and_apply(self):
        finance.create_entry(finance.Entry(account=self.checking, description="IFOOD *RESTAURANTE", kind="variável", day="2026-03-01", amount=4500))
        finance.create_entry(finance.Entry(account=self.checking, description="JA CATEGORIZADO", category="Lazer", kind="variável", day="2026-03-01", amount=1000))
        finance.create_rule(finance.CategoryRule(pattern="ifood", category="Alimentação", kind="variável", tags=["delivery"]))
        res = finance.apply_rules()
        self.assertEqual(res["updated"], 1)
        entries = {e["description"]: e for e in finance.ledger()["entries"]}
        self.assertEqual(entries["IFOOD *RESTAURANTE"]["category"], "Alimentação")
        self.assertEqual(entries["IFOOD *RESTAURANTE"]["tags"], ["delivery"])
        self.assertEqual(entries["JA CATEGORIZADO"]["category"], "Lazer")

    def test_card_csv_import_and_backup(self):
        nubank_csv = "date,title,amount\n2026-03-01,iFood,68.50\n2026-03-02,Pagamento recebido,-500.00\n"
        parsed = parse_statement(nubank_csv, False, card_mode=True)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["amount"], 6850)
        rows = [cards.ImportedCardPurchase(**r) for r in parsed]
        self.assertEqual(cards.import_card_purchases(self.card, rows)["count"], 1)
        self.assertEqual(cards.import_card_purchases(self.card, rows)["count"], 0)
        backup = finance.export_backup()
        self.assertEqual(backup["version"], 1)
        self.assertEqual(len(backup["purchases"]), 1)

    def test_smart_entry_fallback_parser(self):
        accounts = [{"id": self.checking, "name": "Nubank", "type": "checking"}]
        cards_list = [{"id": self.card, "name": "Inter Black"}]
        rules = [{"pattern": "padaria", "category": "Café da manhã", "kind": "variável", "tags": ["manha"]}]

        r1 = _fallback_parse_finance_entry("mercado 320,50 em 2x Inter Black #casa", accounts, cards_list, rules, "2026-03-10")
        self.assertEqual(r1["amount"], 32050)
        self.assertEqual(r1["installments"], 2)
        self.assertEqual(r1["method"], "credit")
        self.assertEqual(r1["card"], self.card)
        self.assertEqual(r1["category"], "Alimentação")
        self.assertIn("casa", r1["tags"])

        r2 = _fallback_parse_finance_entry("freela cliente joao 1.500,00 ontem Nubank", accounts, cards_list, rules, "2026-03-10")
        self.assertEqual(r2["amount"], 150000)
        self.assertEqual(r2["kind"], "entrada")
        self.assertEqual(r2["method"], "debit")
        self.assertEqual(r2["day"], "2026-03-09")
        self.assertEqual(r2["scope"], "profissional")
        self.assertEqual(r2["account"], self.checking)

