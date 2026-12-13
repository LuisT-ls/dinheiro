import tempfile
import unittest
from datetime import date, timedelta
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

    def test_cloud_chat_memory_and_settle_pay_actions(self):
        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Nubank", "opening": 500000, "type": "checking"},
        ).json()["id"]

        # Create a loan, a pending bill plan, and a goal
        loan_id = self.client.post(
            "/api/finance/debts",
            json={
                "name": "Empréstimo Nubank",
                "loan_type": "pessoal",
                "balance": 800000,
                "interest_rate_monthly": 3.5,
                "min_payment": 50000,
                "due_day": 15,
                "creditor": "Nubank",
                "schedule_in_agenda": False,
            },
        ).json()["id"]

        today_iso = assistant._today().isoformat()
        self.client.post(
            "/api/finance/plans",
            json={
                "description": "Aluguel",
                "category": "Moradia",
                "kind": "fixo",
                "day": today_iso,
                "amount": 180000,
                "months": 3,
                "account": acc_id,
            },
        )
        goal_id = self.client.post(
            "/api/finance/goals",
            json={"name": "Reserva de emergência", "target": 1000000, "current": 100000},
        ).json()["id"]

        # Tell the AI to settle the bill, amortize the loan, contribute to the goal, and remember a note
        msg = (
            "Já paguei o aluguel.\n"
            "Amortizei R$ 500 no empréstimo do Nubank.\n"
            "Guardei R$ 400 na reserva de emergência.\n"
            "Lembre que em julho recebo férias."
        )
        res = self.client.post("/api/finance/ai/assistant", json={"message": msg})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        msg_id = body["message_id"]
        types = [a["type"] for a in body["actions"]]
        self.assertIn("settle_plan", types)
        self.assertIn("pay_debt", types)
        self.assertIn("contribute_goal", types)
        self.assertIn("save_memory", types)

        # Verify chat was persisted in cloud/SQLite
        hist = self.client.get("/api/finance/ai/messages").json()["messages"]
        self.assertEqual(len(hist), 2)
        self.assertFalse(hist[1]["applied"])

        # Apply actions and mark message as applied
        applied = self.client.post(
            "/api/finance/ai/apply-actions",
            json={"actions": body["actions"], "message_id": msg_id},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["applied"], 4)

        # Verify all state mutations took effect
        data = self.client.get("/api/finance").json()
        debt = next(d for d in data["debts"] if d["id"] == loan_id)
        self.assertEqual(debt["balance"], 750000)
        goal = next(g for g in data["goals"] if g["id"] == goal_id)
        self.assertEqual(goal["current"], 140000)
        self.assertTrue(data["plans"][0]["rows"][0].get("settled"))

        # Verify memory was saved and CRUD works
        notes = self.client.get("/api/finance/ai/notes").json()["notes"]
        self.assertEqual(len(notes), 1)
        self.assertIn("julho", notes[0]["text"].lower())

        # Verify message marked applied and clear works
        hist_after = self.client.get("/api/finance/ai/messages").json()["messages"]
        self.assertTrue(hist_after[1]["applied"])
        self.assertEqual(self.client.delete("/api/finance/ai/messages").status_code, 200)
        self.assertEqual(self.client.get("/api/finance/ai/messages").json()["messages"], [])

        # Verify AI status endpoint
        st = self.client.get("/api/finance/ai/status").json()
        self.assertIn(st["mode"], ("gemini", "local"))
        self.assertTrue(bool(st["model"]))

    def test_proactive_alerts_and_briefing(self):
        fixed_today = date(2026, 12, 10)
        self.enterContext(patch.object(assistant, "_today", return_value=fixed_today))

        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Conta Corrente", "opening": 800000, "type": "checking"},
        ).json()["id"]

        # High-interest debt (triggers idle_cash alert with 8k checking balance)
        self.client.post(
            "/api/finance/debts",
            json={
                "name": "Empréstimo Caro",
                "loan_type": "pessoal",
                "balance": 500000,
                "interest_rate_monthly": 4.2,
                "min_payment": 40000,
                "due_day": 25,
                "schedule_in_agenda": False,
            },
        )

        # Bill due tomorrow (triggers due_soon alert + upcoming_5d briefing)
        self.client.post(
            "/api/finance/plans",
            json={
                "description": "Energia Elétrica",
                "category": "Moradia",
                "kind": "fixo",
                "day": (fixed_today + timedelta(days=1)).isoformat(),
                "amount": 22000,
                "months": 1,
                "account": acc_id,
            },
        )

        # Silent bill increase: Internet went from R$ 119 (Nov) to R$ 139 (Dec)
        self.client.post(
            "/api/finance/entries",
            json={
                "description": "Internet Fibra",
                "category": "Moradia",
                "kind": "fixo",
                "amount": 11900,
                "account": acc_id,
                "day": "2026-11-05",
            },
        )
        self.client.post(
            "/api/finance/entries",
            json={
                "description": "Internet Fibra",
                "category": "Moradia",
                "kind": "fixo",
                "amount": 13900,
                "account": acc_id,
                "day": "2026-12-05",
            },
        )

        # Budget pace warning: Alimentação at 85% on day 10
        budget_res = self.client.put(
            "/api/finance/budgets",
            json={"category": "Alimentação", "month": "2026-12", "amount": 100000},
        )
        self.assertEqual(budget_res.status_code, 200, budget_res.text)
        self.client.post(
            "/api/finance/entries",
            json={
                "description": "Supermercado",
                "category": "Alimentação",
                "kind": "variável",
                "amount": 85000,
                "account": acc_id,
                "day": "2026-12-08",
            },
        )

        res = self.client.get("/api/finance/ai/alerts")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        kinds = {a["kind"] for a in body["alerts"]}
        self.assertIn("due_soon", kinds)
        self.assertIn("budget_pace", kinds)
        self.assertIn("bill_increase", kinds)
        self.assertIn("idle_cash", kinds)

        briefing = body["briefing"]
        self.assertEqual(briefing["upcoming_5d_count"], 1)
        self.assertEqual(briefing["upcoming_5d_total"], 22000)
        self.assertTrue(len(briefing["highlights"]) >= 2)

    def test_one_off_receipt_and_expense_update_balance(self):
        acc_id = self.client.post(
            "/api/finance/accounts",
            json={"name": "Nubank", "opening": 100000, "type": "checking"},
        ).json()["id"]

        res = self.client.post(
            "/api/finance/ai/assistant",
            json={"message": "Recebi pagamento de R$ 2.500 hoje no Nubank.\nGastei R$ 85,50 no mercado hoje."},
        )
        self.assertEqual(res.status_code, 200, res.text)
        actions = res.json()["actions"]
        self.assertEqual(len(actions), 2)
        self.assertEqual([a["type"] for a in actions], ["create_entry", "create_entry"])
        self.assertEqual(actions[0]["payload"]["kind"], "entrada")
        self.assertEqual(actions[0]["payload"]["amount"], 250000)
        self.assertEqual(actions[0]["payload"]["account"], acc_id)
        self.assertEqual(actions[1]["payload"]["kind"], "variável")
        self.assertEqual(actions[1]["payload"]["amount"], 8550)

        applied = self.client.post(
            "/api/finance/ai/apply-actions",
            json={"actions": actions, "message_id": res.json()["message_id"]},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["applied"], 2)

        # Balance should now be 1000 + 2500 - 85.50 = 3414.50 (341450 cents)
        plan = self.client.get("/api/finance/ai/plan").json()
        self.assertEqual(plan["snapshot"]["liquid"], 341450)

    def test_chatbot_full_dashboard_control(self):
        # 1. Create two accounts + credit card via natural language
        msg1 = (
            "Crie uma conta Nubank com R$ 3.000.\n"
            "Crie uma conta Reserva no Inter com R$ 1.000.\n"
            "Tenho um cartão Nubank com limite de R$ 5.000 fecha dia 25 vence dia 2."
        )
        r1 = self.client.post("/api/finance/ai/assistant", json={"message": msg1})
        self.assertEqual(r1.status_code, 200, r1.text)
        a1 = r1.json()["actions"]
        self.assertEqual([a["type"] for a in a1], ["create_account", "create_account", "create_card"])
        ap1 = self.client.post("/api/finance/ai/apply-actions", json={"actions": a1, "message_id": r1.json()["message_id"]})
        self.assertEqual(ap1.status_code, 200, ap1.text)

        # 2. Transfer between accounts + credit card installment purchase + reconcile balance
        msg2 = (
            "Transferi R$ 500 do Nubank para a Reserva.\n"
            "Comprei um fone de R$ 600 em 3x no cartão Nubank hoje.\n"
            "Meu saldo no Nubank agora é R$ 2.800."
        )
        r2 = self.client.post("/api/finance/ai/assistant", json={"message": msg2})
        self.assertEqual(r2.status_code, 200, r2.text)
        a2 = r2.json()["actions"]
        self.assertEqual([a["type"] for a in a2], ["create_transfer", "create_card_purchase", "reconcile_account"])
        ap2 = self.client.post("/api/finance/ai/apply-actions", json={"actions": a2, "message_id": r2.json()["message_id"]})
        self.assertEqual(ap2.status_code, 200, ap2.text)

        data = self.client.get("/api/finance").json()
        self.assertEqual(len(data["accounts"]), 2)
        self.assertEqual(len(data["cards"]), 1)
        self.assertEqual(data["cards"][0]["used"], 60000)
        self.assertEqual(len(data["invoices"]), 3)

        # 3. Pay open invoice + delete last non-invoice entry
        r3 = self.client.post(
            "/api/finance/ai/assistant",
            json={"message": "Paguei a fatura do cartão Nubank.\nApague o último lançamento."},
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        a3 = r3.json()["actions"]
        self.assertEqual([a["type"] for a in a3], ["pay_invoice", "delete_entry"])
        ap3 = self.client.post("/api/finance/ai/apply-actions", json={"actions": a3, "message_id": r3.json()["message_id"]})
        self.assertEqual(ap3.status_code, 200, ap3.text)

        data_after = self.client.get("/api/finance").json()
        paid_invoices = [i for i in data_after["invoices"] if i.get("paid")]
        self.assertEqual(len(paid_invoices), 1)
        self.assertEqual(data_after["cards"][0]["used"], 40000)

    def test_clt_gross_salary_split_and_deductions(self):
        msg = (
            "Recebo no bruto 3000 reais por mês, dividido em 60% dia 5 e 40% dia 20\n"
            "As datas podem variar, mas em média é todo dia 5 e 20 de todo mês\n"
            "Tem o abatimento do INSS e transporte"
        )
        res = self.client.post("/api/finance/ai/assistant", json={"message": msg})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        actions = body["actions"]
        types = [a["type"] for a in actions]
        self.assertEqual(types, ["update_profile", "create_plan", "create_plan", "save_memory"])
        # Gross 3000 - INSS 253.41 - VT 180.00 = 2566.59 (256659 cents)
        self.assertEqual(actions[0]["payload"]["monthly_net_income"], 256659)
        self.assertEqual(actions[0]["payload"]["salary_days"], [5, 20])
        # Day 5 (60% net after deductions = 136659) and Day 20 (40% adiantamento = 120000)
        self.assertEqual(actions[1]["payload"]["amount"] + actions[2]["payload"]["amount"], 256659)
        self.assertTrue(actions[1]["payload"]["estimated"])
        self.assertTrue(actions[2]["payload"]["estimated"])
        self.assertIn("2.566,59", body["reply"])

        applied = self.client.post(
            "/api/finance/ai/apply-actions",
            json={"actions": actions, "message_id": body["message_id"]},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["applied"], 4)

        plan = self.client.get("/api/finance/ai/plan").json()
        self.assertEqual(plan["profile"]["monthly_net_income"], 256659)
        self.assertEqual(plan["profile"]["salary_days"], [5, 20])
        self.assertEqual(len(plan["memories"]), 1)





