import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from api.routes import assistant, cards, finance, local_finance, wealth
from api.security import require_authenticated_user


class AssistantAndLoansTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(local_finance, "DATABASE", Path(root) / "ledger"))
        for module in (finance, cards, wealth, assistant):
            self.enterContext(patch.object(module, "local_enabled", return_value=True))
        app.dependency_overrides[require_authenticated_user] = lambda: True
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_loan_creation_with_agenda_and_payments(self):
        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Nubank", "opening": 300000, "type": "checking"},
        ).json()["id"]

        created = self.client.post(
            "/api/finance/debts",
            json={
                "name": "Empréstimo Nubank",
                "loan_type": "pessoal",
                "balance": 1200000,
                "original_amount": 1500000,
                "interest_rate_monthly": 3.2,
                "min_payment": 68000,
                "total_installments": 24,
                "paid_installments": 6,
                "due_day": 15,
                "creditor": "Nubank",
                "schedule_in_agenda": True,
                "account": acc_id,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        loan_id = created.json()["id"]
        data = self.client.get("/api/finance").json()
        # 24 - 6 = 18 remaining installments scheduled in plans
        self.assertEqual(len(data["plans"]), 1)
        self.assertEqual(len(data["plans"][0]["rows"]), 18)

        # Pay 1 installment -> increments paid_installments to 7
        p1 = self.client.post(
            f"/api/finance/debts/{loan_id}/pay",
            json={"amount": 68000, "day": "2026-12-15", "payment_kind": "installment", "account": acc_id, "record_entry": True},
        )
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(p1.json()["paid_installments"], 7)
        self.assertEqual(p1.json()["balance"], 1132000)

        # Extra amortization -> keeps paid_installments at 7, lowers balance
        p2 = self.client.post(
            f"/api/finance/debts/{loan_id}/pay",
            json={"amount": 100000, "day": "2026-12-16", "payment_kind": "extra", "account": acc_id, "record_entry": True},
        )
        self.assertEqual(p2.status_code, 200)
        self.assertEqual(p2.json()["paid_installments"], 7)
        self.assertEqual(p2.json()["balance"], 1032000)

    def test_assistant_life_story_actions_and_master_plan(self):
        self.client.post(
            "/api/finance/accounts",
            json={"name": "Conta Principal", "opening": 150000, "type": "checking"},
        )
        story = (
            "Ganho R$ 6.200 dia 5.\n"
            "Tenho um empréstimo no Nubank de R$ 12.000 pagando R$ 680 a 3,2% em 24x já paguei 6 dia 12.\n"
            "Tenho outro empréstimo no Inter de R$ 4.500 pagando R$ 350 a 4,5% em 18x dia 20.\n"
            "Pago aluguel de R$ 1.800 dia 10 e quero quitar tudo o mais rápido possível."
        )
        res = self.client.post("/api/finance/ai/assistant", json={"message": story})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        actions = body["actions"]
        types = [a["type"] for a in actions]
        self.assertIn("update_profile", types)
        self.assertEqual(types.count("create_debt"), 2)
        self.assertIn("create_plan", types)
        self.assertIn("create_goal", types)

        # Apply all AI-proposed actions atomically
        applied = self.client.post("/api/finance/ai/apply-actions", json={"actions": actions})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["applied"], len(actions))

        # Verify master plan prioritizes highest-rate loan (Inter 4.5% a.m.) and calculates savings
        plan_res = self.client.get("/api/finance/ai/plan")
        self.assertEqual(plan_res.status_code, 200, plan_res.text)
        plan = plan_res.json()
        self.assertEqual(plan["snapshot"]["active_loans_count"], 2)
        self.assertEqual(plan["snapshot"]["expected_income"], 620000)
        self.assertEqual(plan["loan_plan"]["priority_loan"]["name"], "Empréstimo Inter")
        self.assertGreater(plan["loan_plan"]["recommended_extra_monthly"], 0)
        self.assertGreater(plan["loan_plan"]["interest_saved"], 0)
        self.assertTrue(len(plan["salary_allocation"]) >= 3)

