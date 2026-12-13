import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.main import app
from api.routes import cards, finance, local_finance, wealth
from api.security import require_authenticated_user


class WealthV3Tests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(local_finance, "DATABASE", Path(root) / "ledger"))
        for module in (finance, cards, wealth):
            self.enterContext(patch.object(module, "local_enabled", return_value=True))
        app.dependency_overrides[require_authenticated_user] = lambda: True
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_splits_reimbursable_irpf_and_multicurrency(self):
        acc = self.client.post(
            "/api/finance/accounts",
            json={"name": "Wise USD", "opening": 100000, "type": "checking", "currency": "USD"},
        )
        self.assertEqual(acc.status_code, 201)
        acc_id = acc.json()["id"]

        # Invalid split sum rejected
        bad = self.client.post(
            "/api/finance/entries",
            json={
                "account": acc_id,
                "description": "Mercado",
                "category": "Alimentação",
                "kind": "variável",
                "day": "2026-04-05",
                "amount": 30000,
                "splits": [
                    {"category": "Alimentação", "amount": 20000},
                    {"category": "Limpeza", "amount": 5000},
                ],
            },
        )
        self.assertEqual(bad.status_code, 422)

        # Valid split + reimbursable + IRPF metadata
        good = self.client.post(
            "/api/finance/entries",
            json={
                "account": acc_id,
                "description": "Clínica & Farmácia",
                "merchant": "Clínica Vida",
                "category": "Saúde",
                "kind": "variável",
                "day": "2026-04-05",
                "amount": 30000,
                "splits": [
                    {"category": "Saúde", "amount": 22000, "description": "Consulta"},
                    {"category": "Farmácia", "amount": 8000, "description": "Remédios"},
                ],
                "reimbursable": 5000,
                "reimbursed_by": "Plano",
                "tax_deductible": True,
                "tax_category": "saude",
                "provider_doc": "12.345.678/0001-90",
                "currency": "USD",
                "original_currency_amount": 5200,
                "fx_rate": 5.77,
            },
        )
        self.assertEqual(good.status_code, 201, good.text)
        body = good.json()
        self.assertEqual(len(body["splits"]), 2)
        self.assertEqual(body["reimbursable"], 5000)
        self.assertTrue(body["tax_deductible"])
        self.assertEqual(body["merchant"], "Clínica Vida")

    def test_investments_debts_sinking_funds_and_rollover(self):
        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Inter", "opening": 500000, "type": "checking"},
        ).json()["id"]

        # Investment + dividend deposit into bank account
        inv = self.client.post(
            "/api/finance/investments",
            json={
                "name": "Tesouro Selic 2029",
                "ticker": "SELIC29",
                "asset_class": "tesouro",
                "institution": "Inter",
                "quantity": 2.0,
                "avg_price": 150000,
                "current_price": 162000,
                "annual_yield_pct": 11.2,
            },
        )
        self.assertEqual(inv.status_code, 201)
        inv_id = inv.json()["id"]

        div = self.client.post(
            f"/api/finance/investments/{inv_id}/dividend",
            json={"day": "2026-04-10", "amount": 4500, "kind": "rendimento", "account": acc_id, "record_entry": True},
        )
        self.assertEqual(div.status_code, 200)
        self.assertEqual(len(div.json()["dividends"]), 1)

        # Debt + amortization payment into bank account
        debt = self.client.post(
            "/api/finance/debts",
            json={"name": "Financiamento Carro", "balance": 2000000, "interest_rate_monthly": 1.35, "min_payment": 95000, "due_day": 15},
        )
        self.assertEqual(debt.status_code, 201)
        debt_id = debt.json()["id"]
        paid = self.client.post(
            f"/api/finance/debts/{debt_id}/pay",
            json={"amount": 100000, "day": "2026-04-15", "account": acc_id, "record_entry": True},
        )
        self.assertEqual(paid.status_code, 200)
        self.assertEqual(paid.json()["balance"], 1900000)

        # Sinking fund (IPVA) + contribute
        sf = self.client.post(
            "/api/finance/sinking-funds",
            json={"name": "IPVA 2027", "target_amount": 240000, "saved_amount": 40000, "due_date": "2027-01-15", "recurrence": "annual"},
        )
        self.assertEqual(sf.status_code, 201)
        sf_id = sf.json()["id"]
        contrib = self.client.post(f"/api/finance/sinking-funds/{sf_id}/contribute", json={"amount": 20000})
        self.assertEqual(contrib.status_code, 200)
        self.assertEqual(contrib.json()["saved_amount"], 60000)

        # Rollover budget copy preserves rollover=True
        self.client.put("/api/finance/budgets", json={"category": "Lazer", "month": "2026-03", "amount": 50000, "rollover": True})
        self.client.post("/api/finance/budgets/copy", json={"source_month": "2026-03", "target_month": "2026-04"})
        data = self.client.get("/api/finance").json()
        self.assertEqual(len(data["entries"]), 2)
        self.assertEqual(len(data["investments"]), 1)
        self.assertEqual(len(data["debts"]), 1)
        self.assertEqual(len(data["sinking_funds"]), 1)
        apr_budget = next(b for b in data["budgets"] if b["month"] == "2026-04")
        self.assertTrue(apr_budget["rollover"])

    def test_backup_restore_ai_chat_and_open_finance_status(self):
        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Nubank", "opening": 250000, "type": "checking"},
        ).json()["id"]
        self.client.post(
            "/api/finance/entries",
            json={"account": acc_id, "description": "iFood Jantar", "category": "Alimentação", "kind": "variável", "day": "2026-12-10", "amount": 8900},
        )

        # AI Copilot conversational answer (local fallback works deterministically)
        chat1 = self.client.post("/api/finance/ai/chat", json={"question": "Posso comprar um monitor de R$ 1.500 em 5x?"})
        self.assertEqual(chat1.status_code, 200)
        self.assertIn("1.500", chat1.json()["answer"])

        chat2 = self.client.post("/api/finance/ai/chat", json={"question": "Quanto gastei com ifood?"})
        self.assertEqual(chat2.status_code, 200)
        self.assertIn("89,00", chat2.json()["answer"])

        # Open Finance status
        of = self.client.get("/api/finance/open-finance/status")
        self.assertEqual(of.status_code, 200)
        self.assertEqual(of.json()["provider"], "pluggy")

        # Export & Restore replace mode
        backup = self.client.get("/api/finance/export").json()
        self.client.delete(f"/api/finance/accounts/{acc_id}")
        self.assertEqual(self.client.get("/api/finance").json()["accounts"], [])
        restored = self.client.post("/api/finance/restore", json={"version": 1, "mode": "replace", "data": backup})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(len(self.client.get("/api/finance").json()["accounts"]), 1)
        self.assertEqual(len(self.client.get("/api/finance").json()["entries"]), 1)

