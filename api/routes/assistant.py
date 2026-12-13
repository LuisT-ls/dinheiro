"""Autonomous AI Financial Assistant: Master Plan, Loan Payoff Strategy, and 1-Click Action Executor."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from datetime import date, datetime, timedelta
from secrets import token_hex
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..rate_limit import enforce_rate_limit
from ..security import require_authenticated_user
from ..services import gemini_service
from .finance import (
    Budget,
    Entry,
    Goal,
    Plan,
    installments as build_plan_installments,
    ledger,
    local_enabled,
    require_account,
)
from .finance_store import atomic
from .wealth import Debt, Investment, SinkingFund

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/ai", dependencies=[Depends(require_authenticated_user)])

PrimaryFocus = Literal["quitar_dividas", "reserva", "investir", "equilibrado"]
RiskProfile = Literal["conservador", "moderado", "arrojado"]
PayoffStrategy = Literal["avalanche", "snowball"]
ActionType = Literal[
    "create_debt",
    "create_plan",
    "create_entry",
    "create_goal",
    "set_budget",
    "create_investment",
    "create_sinking_fund",
    "update_profile",
]


class AssistantProfile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    monthly_net_income: int = Field(default=0, strict=True, ge=0, le=99999999999)
    salary_days: list[int] = Field(default_factory=lambda: [5], max_length=4)
    primary_focus: PrimaryFocus = "quitar_dividas"
    risk_profile: RiskProfile = "moderado"
    strategy: PayoffStrategy = "avalanche"
    notes: str | None = Field(default=None, max_length=1200)


class ProposedAction(BaseModel):
    id: str = Field(default_factory=lambda: token_hex(5))
    type: ActionType
    label: str = Field(min_length=1, max_length=220)
    payload: dict[str, Any]


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=3000)


class AssistantMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    message: str = Field(min_length=2, max_length=3000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=12)


class ApplyActionsRequest(BaseModel):
    actions: list[ProposedAction] = Field(min_length=1, max_length=25)


def _today() -> date:
    return datetime.now(ZoneInfo("America/Bahia")).date()


def _brl(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    val = abs(cents) / 100
    return f"{sign}R$ " + f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _simulate_loans(debts: list[dict], extra_monthly: int, strategy: PayoffStrategy) -> dict:
    active = [
        {
            "id": d.get("id", ""),
            "name": d.get("name", "Empréstimo"),
            "remaining": int(d.get("balance", 0)),
            "rate": float(d.get("interest_rate_monthly", 0.0)),
            "min_payment": max(1, int(d.get("min_payment", 1))),
            "paid_month": 0,
        }
        for d in debts
        if int(d.get("balance", 0)) > 0
    ]
    if not active:
        return {"months": 0, "total_interest": 0, "total_paid": 0, "order": [], "capped": False}

    month = 0
    total_interest = 0
    total_paid = 0
    order = []
    max_months = 360

    while any(d["remaining"] > 0 for d in active) and month < max_months:
        month += 1
        for d in active:
            if d["remaining"] <= 0:
                continue
            interest = round(d["remaining"] * (d["rate"] / 100.0))
            d["remaining"] += interest
            total_interest += interest

        extra_pool = max(0, extra_monthly)
        for d in active:
            if d["remaining"] <= 0:
                extra_pool += d["min_payment"]
                continue
            pay = min(d["remaining"], d["min_payment"])
            d["remaining"] -= pay
            total_paid += pay
            if pay < d["min_payment"]:
                extra_pool += d["min_payment"] - pay
            if d["remaining"] == 0 and not d["paid_month"]:
                d["paid_month"] = month
                order.append({"id": d["id"], "name": d["name"], "month": month, "rate": d["rate"]})

        targets = [d for d in active if d["remaining"] > 0]
        targets.sort(
            key=(lambda x: x["remaining"]) if strategy == "snowball" else (lambda x: (-x["rate"], x["remaining"]))
        )
        for t in targets:
            if extra_pool <= 0:
                break
            pay = min(t["remaining"], extra_pool)
            t["remaining"] -= pay
            extra_pool -= pay
            total_paid += pay
            if t["remaining"] == 0 and not t["paid_month"]:
                t["paid_month"] = month
                order.append({"id": t["id"], "name": t["name"], "month": month, "rate": t["rate"]})

    return {
        "months": month,
        "total_interest": total_interest,
        "total_paid": total_paid,
        "order": order,
        "capped": any(d["remaining"] > 0 for d in active),
    }


def _add_months(dt: date, months: int) -> str:
    total = dt.year * 12 + (dt.month - 1) + months
    ny, nm = divmod(total, 12)
    return f"{nm + 1:02d}/{ny}"


def build_master_plan(data: dict, today_dt: date) -> dict:
    """Compute a complete, actionable financial plan from the user's real ledger and profile."""
    today_iso = today_dt.isoformat()
    month = today_iso[:7]
    profiles = data.get("assistant_profile") or []
    profile = next((p for p in profiles if p.get("id") == "main"), profiles[0] if profiles else {})
    strategy: PayoffStrategy = profile.get("strategy") or "avalanche"
    focus: PrimaryFocus = profile.get("primary_focus") or "quitar_dividas"

    accounts = [a for a in data.get("accounts", []) if not a.get("archived")]
    entries = data.get("entries", [])
    purchases = data.get("purchases", [])
    invoices = data.get("invoices", [])
    plans = data.get("plans", [])
    goals = [g for g in data.get("goals", []) if not g.get("archived")]
    investments = data.get("investments", [])
    debts = data.get("debts", [])
    sinking_funds = data.get("sinking_funds", [])
    budgets = data.get("budgets", [])

    # 1. Account balances
    balances = {a["id"]: int(a.get("opening", 0)) for a in accounts}
    for e in entries:
        acc = e.get("account")
        if acc in balances:
            balances[acc] += e["amount"] if e["kind"] == "entrada" else -e["amount"]
        if e.get("kind") == "transferência" and e.get("destination") in balances:
            balances[e["destination"]] += e["amount"]

    liquid = sum(balances[a["id"]] for a in accounts if a.get("type", "checking") not in ("savings", "investment"))
    reserves = sum(balances[a["id"]] for a in accounts if a.get("type") in ("savings", "investment"))
    invested = sum(round(float(i.get("quantity", 0)) * int(i.get("current_price", 0))) for i in investments)
    open_invoices = sum(int(i.get("amount", 0)) for i in invoices if not i.get("paid"))
    active_debts = [d for d in debts if int(d.get("balance", 0)) > 0]
    total_debt = sum(int(d.get("balance", 0)) for d in active_debts)
    total_debt_min = sum(int(d.get("min_payment", 0)) for d in active_debts)
    net_worth = liquid + reserves + invested - open_invoices - total_debt

    # 2. Monthly income & fixed commitments
    planned_income_month = sum(
        int(r["amount"])
        for p in plans
        for r in p.get("rows", [])
        if r.get("kind") == "entrada" and str(r.get("day", "")).startswith(month)
    )
    actual_income_month = sum(
        int(e["amount"])
        for e in entries
        if not e.get("invoice") and e.get("kind") == "entrada" and str(e.get("day", "")).startswith(month)
    )
    expected_income = max(planned_income_month, actual_income_month, int(profile.get("monthly_net_income") or 0))

    planned_fixed_month = sum(
        int(r["amount"])
        for p in plans
        for r in p.get("rows", [])
        if r.get("kind") == "fixo" and str(r.get("day", "")).startswith(month) and "emprestimo" not in (r.get("tags") or [])
    )
    actual_fixed_month = sum(
        int(t["amount"])
        for t in [*[e for e in entries if not e.get("invoice")], *purchases]
        if t.get("kind") == "fixo" and str(t.get("day", "")).startswith(month) and "emprestimo" not in (t.get("tags") or [])
    )
    fixed_bills = max(planned_fixed_month, actual_fixed_month)

    actual_var_month = sum(
        max(0, int(t["amount"]) - int(t.get("reimbursable") or 0))
        for t in [*[e for e in entries if not e.get("invoice")], *purchases]
        if t.get("kind") == "variável" and str(t.get("day", "")).startswith(month)
    )
    essential_monthly = max(fixed_bills + total_debt_min, actual_fixed_month + actual_var_month, 1)

    # Sinking funds monthly invisible cost
    sinking_monthly = 0
    for sf in sinking_funds:
        rem = max(0, int(sf.get("target_amount", 0)) - int(sf.get("saved_amount", 0)))
        due_str = str(sf.get("due_date", today_iso))
        dy, dm = int(due_str[:4]), int(due_str[5:7])
        m_left = max(1, (dy - today_dt.year) * 12 + (dm - today_dt.month))
        sinking_monthly += math.ceil(rem / m_left)

    # 3. Runway & Health Score (0-100)
    runway_months = round((max(0, liquid) + max(0, reserves)) / essential_monthly, 1) if essential_monthly > 1 else 0.0
    debt_to_income_pct = round((total_debt_min / expected_income) * 100) if expected_income > 0 else 0
    savings_rate_pct = (
        round(((expected_income - (fixed_bills + actual_var_month + total_debt_min)) / expected_income) * 100)
        if expected_income > 0
        else 0
    )
    overdue_count = sum(
        1
        for p in plans
        for r in p.get("rows", [])
        if not r.get("settled") and str(r.get("day", "")) < today_iso
    ) + sum(1 for inv in invoices if not inv.get("paid") and str(inv.get("due", "")) < today_iso)

    score_reserve = min(30, round(min(runway_months, 6.0) / 6.0 * 30))
    score_debt = 30 if total_debt == 0 else max(0, 30 - min(30, round(debt_to_income_pct * 0.75)))
    score_savings = max(0, min(25, round(max(0, savings_rate_pct) / 20.0 * 25)))
    score_punctuality = max(0, 15 - overdue_count * 5)
    health_score = max(0, min(100, score_reserve + score_debt + score_savings + score_punctuality))
    health_grade = (
        "Excelente" if health_score >= 85
        else "Saudável" if health_score >= 70
        else "Estável" if health_score >= 50
        else "Em atenção" if health_score >= 30
        else "Crítico"
    )

    # 4. Smart Salary Allocation & Recommended Extra Debt Amortization
    variable_allowance = round(expected_income * 0.22) if expected_income > 0 else 0
    free_after_essentials = max(0, expected_income - fixed_bills - total_debt_min - sinking_monthly - variable_allowance)

    if active_debts:
        max_rate_monthly = max(float(d.get("interest_rate_monthly", 0.0)) for d in active_debts)
        max_rate_annual = ((1 + max_rate_monthly / 100.0) ** 12 - 1) * 100.0
        # If mini emergency fund (< 1 month essential) is missing, split 30% reserve / 70% debt attack
        if runway_months < 1.0 and focus != "investir":
            recommended_reserve = round(free_after_essentials * 0.30)
            recommended_extra_debt = free_after_essentials - recommended_reserve
            recommended_invest = 0
        elif max_rate_annual > 12.0 or focus == "quitar_dividas":
            recommended_extra_debt = round(free_after_essentials * 0.80)
            recommended_reserve = free_after_essentials - recommended_extra_debt
            recommended_invest = 0
        else:
            recommended_extra_debt = round(free_after_essentials * 0.50)
            recommended_reserve = round(free_after_essentials * 0.20)
            recommended_invest = free_after_essentials - recommended_extra_debt - recommended_reserve
    else:
        max_rate_monthly = 0.0
        max_rate_annual = 0.0
        recommended_extra_debt = 0
        if runway_months < 6.0:
            recommended_reserve = round(free_after_essentials * 0.60)
            recommended_invest = free_after_essentials - recommended_reserve
        else:
            recommended_reserve = round(free_after_essentials * 0.15)
            recommended_invest = free_after_essentials - recommended_reserve

    # 5. Loan Payoff Simulation (Baseline vs AI Plan)
    sim_baseline = _simulate_loans(active_debts, 0, strategy)
    sim_ai = _simulate_loans(active_debts, recommended_extra_debt, strategy)
    sim_avalanche = _simulate_loans(active_debts, recommended_extra_debt, "avalanche")
    sim_snowball = _simulate_loans(active_debts, recommended_extra_debt, "snowball")

    priority_loan = None
    if active_debts:
        ranked = sorted(
            active_debts,
            key=(lambda d: int(d["balance"])) if strategy == "snowball" else (lambda d: (-float(d.get("interest_rate_monthly", 0)), int(d["balance"]))),
        )
        top = ranked[0]
        annual_pct = round(((1 + float(top.get("interest_rate_monthly", 0)) / 100.0) ** 12 - 1) * 100.0, 1)
        priority_loan = {
            "id": top["id"],
            "name": top["name"],
            "balance": int(top["balance"]),
            "interest_rate_monthly": float(top.get("interest_rate_monthly", 0)),
            "interest_rate_annual": annual_pct,
            "min_payment": int(top["min_payment"]),
            "recommended_total_payment": int(top["min_payment"]) + recommended_extra_debt,
        }

    invest_vs_debt_verdict = (
        f"Priorize quitar **{priority_loan['name']}** ({priority_loan['interest_rate_monthly']}% a.m. ≈ {priority_loan['interest_rate_annual']}% a.a.). "
        "Esse juro é mais caro que a renda fixa (~11% a.a.); cada R$ 100 amortizados rendem esse percentual garantido e livre de IR."
        if priority_loan and priority_loan["interest_rate_annual"] > 12.0
        else (
            "Seus empréstimos têm juros baixos (abaixo do rendimento da renda fixa). Vale equilibrar amortizações com reserva e investimentos."
            if priority_loan
            else "Você está livre de empréstimos! Foque em manter 6 meses de reserva e direcionar o excedente para investimentos."
        )
    )

    salary_allocation = [
        {"label": "Contas fixas e moradia", "amount": fixed_bills, "kind": "essential"},
        {"label": "Parcelas mínimas de empréstimos", "amount": total_debt_min, "kind": "debt"},
        {"label": "Provisão de sazonais (IPVA/IPTU)", "amount": sinking_monthly, "kind": "sinking"},
        {"label": "Amortização extra de empréstimos (Plano IA)", "amount": recommended_extra_debt, "kind": "debt_attack"},
        {"label": "Reserva de emergência", "amount": recommended_reserve, "kind": "reserve"},
        {"label": "Investimentos", "amount": recommended_invest, "kind": "invest"},
        {"label": "Gastos variáveis / Livre", "amount": variable_allowance, "kind": "lifestyle"},
    ]

    # 6. Actionable Weekly/Monthly Checklist
    checklist: list[dict[str, Any]] = []
    next_7 = (today_dt + timedelta(days=7)).isoformat()
    for inv in invoices:
        if not inv.get("paid") and str(inv.get("closing", "")) <= today_iso:
            checklist.append({
                "priority": "high",
                "title": f"Pagar fatura fechada ({_brl(int(inv['amount']))})",
                "detail": f"Vencimento em {inv['due'].split('-')[2]}/{inv['due'].split('-')[1]}",
                "target": "Cartões",
            })
    for p in plans:
        for r in p.get("rows", []):
            if not r.get("settled") and str(r.get("day", "")) <= next_7:
                is_late = str(r.get("day", "")) < today_iso
                checklist.append({
                    "priority": "high" if is_late else "medium",
                    "title": f"{'Atrasado' if is_late else 'Vence em breve'}: {r['description']} ({_brl(int(r['amount']))})",
                    "detail": f"Data {r['day'].split('-')[2]}/{r['day'].split('-')[1]}",
                    "target": "Planejamento",
                })
    if priority_loan and recommended_extra_debt > 0:
        checklist.append({
            "priority": "medium",
            "title": f"Amortizar {_brl(recommended_extra_debt)} extra em {priority_loan['name']}",
            "detail": f"Economiza {_brl(max(0, sim_baseline['total_interest'] - sim_ai['total_interest']))} em juros totais",
            "target": "Patrimônio",
        })
    if expected_income == 0:
        checklist.append({
            "priority": "medium",
            "title": "Informe seu salário para a IA montar sua distribuição mensal",
            "detail": "Conte no chat abaixo ou use Planejar salário",
            "target": "Assistente",
        })
    if not active_debts and not investments and expected_income > 0:
        checklist.append({
            "priority": "low",
            "title": "Comece sua carteira de investimentos",
            "detail": f"Você tem espaço para aportar até {_brl(recommended_invest + recommended_reserve)}/mês",
            "target": "Patrimônio",
        })

    return {
        "today": today_iso,
        "month": month,
        "profile": {
            "monthly_net_income": int(profile.get("monthly_net_income") or 0),
            "salary_days": profile.get("salary_days") or [5],
            "primary_focus": focus,
            "risk_profile": profile.get("risk_profile") or "moderado",
            "strategy": strategy,
            "notes": profile.get("notes") or "",
        },
        "health": {
            "score": health_score,
            "grade": health_grade,
            "runway_months": runway_months,
            "debt_to_income_pct": debt_to_income_pct,
            "savings_rate_pct": savings_rate_pct,
            "overdue_count": overdue_count,
            "breakdown": {
                "reserve": score_reserve,
                "debt": score_debt,
                "savings": score_savings,
                "punctuality": score_punctuality,
            },
        },
        "snapshot": {
            "expected_income": expected_income,
            "fixed_bills": fixed_bills,
            "actual_var_month": actual_var_month,
            "total_debt": total_debt,
            "total_debt_min": total_debt_min,
            "liquid": liquid,
            "reserves": reserves,
            "invested": invested,
            "open_invoices": open_invoices,
            "net_worth": net_worth,
            "active_loans_count": len(active_debts),
        },
        "loan_plan": {
            "strategy": strategy,
            "recommended_extra_monthly": recommended_extra_debt,
            "priority_loan": priority_loan,
            "baseline_months": sim_baseline["months"],
            "baseline_interest": sim_baseline["total_interest"],
            "ai_months": sim_ai["months"],
            "ai_interest": sim_ai["total_interest"],
            "months_saved": max(0, sim_baseline["months"] - sim_ai["months"]),
            "interest_saved": max(0, sim_baseline["total_interest"] - sim_ai["total_interest"]),
            "debt_free_label": _add_months(today_dt, sim_ai["months"]) if sim_ai["months"] > 0 else None,
            "avalanche_interest": sim_avalanche["total_interest"],
            "snowball_interest": sim_snowball["total_interest"],
            "order": sim_ai["order"],
            "verdict": invest_vs_debt_verdict,
        },
        "salary_allocation": [s for s in salary_allocation if s["amount"] > 0],
        "checklist": checklist[:8],
    }


@router.get("/profile")
def get_assistant_profile():
    data = ledger()
    profiles = data.get("assistant_profile") or []
    found = next((p for p in profiles if p.get("id") == "main"), None)
    return found or AssistantProfile().model_dump()


@router.put("/profile")
def save_assistant_profile(profile: AssistantProfile):
    def store(read, write):
        payload = profile.model_dump(mode="json")
        write("assistant_profile", "main", payload)
        return {**payload, "id": "main"}

    return atomic(local_enabled(), store)


@router.get("/plan")
def get_master_plan():
    return build_master_plan(ledger(), _today())


# ---- Conversational AI Assistant + Structured Action Proposer ----

class _GeminiAssistantOutput(BaseModel):
    reply: str = Field(min_length=1, max_length=6000)
    actions: list[ProposedAction] = Field(default_factory=list, max_length=15)


def _extract_local_actions(message: str, plan: dict, today_dt: date) -> tuple[str, list[ProposedAction]]:
    """Deterministic PT-BR life-story parser + CFP financial planner fallback."""
    actions: list[ProposedAction] = []
    norm = gemini_service._normalizar(message)
    clauses = [c.strip() for c in re.split(r"[\n;]+|(?:\.\s+)", message) if c.strip()]

    detected_salary = 0
    detected_loans = []
    detected_bills = []

    for clause in clauses:
        cnorm = gemini_service._normalizar(clause)

        # 1. Detect salary / monthly income
        sal_match = re.search(
            r"(?:ganho|salario|salário|recebo|renda(?:\s+liquida|\s+líquida)?)\s*(?:de\s*)?(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)",
            clause,
            flags=re.I,
        )
        if sal_match:
            cents = round(gemini_service._parse_brl_number(sal_match.group(1)) * 100)
            if cents >= 50000:
                detected_salary = cents
                day_m = re.search(r"\bdia\s+(\d{1,2})\b", clause, flags=re.I)
                sal_day = min(28, max(1, int(day_m.group(1)))) if day_m else 5
                first_date = date(today_dt.year, today_dt.month, sal_day).isoformat()
                actions.append(
                    ProposedAction(
                        type="update_profile",
                        label=f"Atualizar renda mensal no perfil para {_brl(cents)} (dia {sal_day})",
                        payload={"monthly_net_income": cents, "salary_days": [sal_day], "notes": message[:600]},
                    )
                )
                actions.append(
                    ProposedAction(
                        type="create_plan",
                        label=f"Agendar salário mensal de {_brl(cents)} todo dia {sal_day} (12 meses)",
                        payload={
                            "description": "Salário mensal",
                            "category": "Salário",
                            "kind": "entrada",
                            "day": first_date,
                            "amount": cents,
                            "months": 12,
                            "estimated": True,
                        },
                    )
                )

        # 2. Detect loans / debts
        if any(w in cnorm for w in ("emprestimo", "financiamento", "consignado", "divida", "parcela do banco")):
            # Try to extract loan name/bank, balance, monthly payment, interest rate, installments
            nums = [
                (m.group(0), round(gemini_service._parse_brl_number(m.group(1)) * 100), m.start())
                for m in re.finditer(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?!\s*%|\s*x\b|\s*parcelas?|\s*meses?)", clause, flags=re.I)
            ]
            rate_m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*%", clause)
            rate = float(rate_m.group(1).replace(",", ".")) if rate_m else 2.5
            inst_m = re.search(r"\b(\d{1,3})\s*(?:x|vezes|parcelas?)\b", clause, flags=re.I)
            total_inst = int(inst_m.group(1)) if inst_m else None
            paid_m = re.search(r"(?:ja\s+paguei|paguei)\s+(\d{1,3})", cnorm)
            paid_inst = int(paid_m.group(1)) if paid_m else 0
            due_m = re.search(r"\bdia\s+(\d{1,2})\b", clause, flags=re.I)
            due_day = min(31, max(1, int(due_m.group(1)))) if due_m else 10

            # Filter out day numbers from nums
            money_vals = [c for _, c, _ in nums if c >= 5000]
            if money_vals:
                balance = max(money_vals)
                min_pay = min(money_vals) if len(money_vals) >= 2 and min(money_vals) < balance else max(10000, round(balance / (total_inst or 18)))
                bank_m = re.search(r"\b(nubank|inter|itau|itaú|bradesco|santander|caixa|bb|banco do brasil|c6|picpay|mercado pago|pan|bmg|safra|sicoob|sicredi)\b", clause, flags=re.I)
                creditor = bank_m.group(1).title() if bank_m else None
                loan_type = (
                    "consignado" if "consignado" in cnorm
                    else "financiamento" if "financiamento" in cnorm
                    else "cartao" if "cartao" in cnorm or "fatura" in cnorm
                    else "familiar" if any(w in cnorm for w in ("amigo", "pai", "mae", "familiar", "irmao"))
                    else "pessoal"
                )
                label_name = f"Empréstimo {creditor}" if creditor else ("Financiamento" if loan_type == "financiamento" else f"Empréstimo #{len(detected_loans) + 1}")
                detected_loans.append((label_name, balance, rate, min_pay))
                actions.append(
                    ProposedAction(
                        type="create_debt",
                        label=f"Cadastrar {label_name} · saldo {_brl(balance)}, parcela {_brl(min_pay)}/mês ({rate}% a.m.)",
                        payload={
                            "name": label_name,
                            "loan_type": loan_type,
                            "balance": balance,
                            "original_amount": balance,
                            "interest_rate_monthly": rate,
                            "min_payment": min_pay,
                            "total_installments": total_inst,
                            "paid_installments": paid_inst,
                            "due_day": due_day,
                            "creditor": creditor,
                            "schedule_in_agenda": True,
                        },
                    )
                )

        # 3. Detect recurring fixed bills (aluguel, internet, luz, água, condomínio, academia, plano)
        for bill_kw, bill_name, bill_cat in (
            ("aluguel", "Aluguel", "Moradia"),
            ("condominio", "Condomínio", "Moradia"),
            ("internet", "Internet", "Moradia"),
            ("energia", "Energia elétrica", "Moradia"),
            ("luz", "Conta de luz", "Moradia"),
            ("agua", "Conta de água", "Moradia"),
            ("academia", "Academia", "Saúde"),
            ("plano de saude", "Plano de saúde", "Saúde"),
            ("faculdade", "Faculdade", "Educação"),
            ("escola", "Escola", "Educação"),
        ):
            if bill_kw in cnorm:
                bm = re.search(
                    rf"{bill_kw}[^0-9]{{0,25}}(?:r\$\s*)?(\d{{1,3}}(?:\.\d{{3}})+(?:,\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)",
                    cnorm,
                ) or re.search(
                    rf"(?:r\$\s*)?(\d{{1,3}}(?:\.\d{{3}})+(?:,\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)\s*(?:de\s+)?{bill_kw}",
                    cnorm,
                )
                if bm:
                    cents = round(gemini_service._parse_brl_number(bm.group(1)) * 100)
                    if cents >= 1000:
                        dm = re.search(r"\bdia\s+(\d{1,2})\b", clause, flags=re.I)
                        dd = min(28, max(1, int(dm.group(1)))) if dm else 10
                        detected_bills.append((bill_name, cents))
                        actions.append(
                            ProposedAction(
                                type="create_plan",
                                label=f"Agendar {bill_name} · {_brl(cents)}/mês (dia {dd}, 12 meses)",
                                payload={
                                    "description": bill_name,
                                    "category": bill_cat,
                                    "kind": "fixo",
                                    "day": date(today_dt.year, today_dt.month, dd).isoformat(),
                                    "amount": cents,
                                    "months": 12,
                                },
                            )
                        )

    # 4. If user asked to create budgets/goals or gave salary + loans, suggest smart budget & emergency goal
    if detected_salary > 0 and any(w in norm for w in ("quitar", "plano", "organizar", "guardar", "planeja")):
        mini_reserve = max(100000, round(detected_salary * 1.5))
        actions.append(
            ProposedAction(
                type="create_goal",
                label=f"Criar meta Reserva de Emergência inicial · {_brl(mini_reserve)}",
                payload={"name": "Reserva de emergência inicial", "target": mini_reserve, "current": 0},
            )
        )
        actions.append(
            ProposedAction(
                type="set_budget",
                label=f"Definir limite mensal para Alimentação ({_brl(round(detected_salary * 0.15))})",
                payload={"category": "Alimentação", "month": today_dt.isoformat()[:7], "amount": round(detected_salary * 0.15), "rollover": True},
            )
        )
        actions.append(
            ProposedAction(
                type="set_budget",
                label=f"Definir limite mensal para Lazer ({_brl(round(detected_salary * 0.08))})",
                payload={"category": "Lazer", "month": today_dt.isoformat()[:7], "amount": round(detected_salary * 0.08), "rollover": True},
            )
        )

    # Build a rich, clear CFP response
    lines: list[str] = []
    if actions:
        lines.append(f"Entendi tudo que você me contou! Organizei **{len(actions)} ação(ões) pronta(s)** abaixo para configurar seu financeiro automaticamente com 1 clique:")
        if detected_salary:
            lines.append(f"- **Salário identificado:** {_brl(detected_salary)}/mês")
        if detected_loans:
            total_l = sum(b for _, b, _, _ in detected_loans)
            total_p = sum(p for _, _, _, p in detected_loans)
            top = sorted(detected_loans, key=lambda x: -x[2])[0]
            lines.append(f"- **Empréstimos identificados:** {len(detected_loans)} contrato(s), saldo total {_brl(total_l)}, parcelas {_brl(total_p)}/mês.")
            lines.append(f"- **Prioridade #1 (Avalanche):** atacar **{top[0]}** ({top[2]}% a.m.) primeiro com toda sobra extra mensal para cortar juros rapidamente.")
        if detected_bills:
            lines.append(f"- **Contas fixas identificadas:** " + ", ".join(f"{n} ({_brl(v)})" for n, v in detected_bills))
        lines.append("\nRevise as caixas abaixo e clique em **Aplicar ações selecionadas** — eu cadastro os empréstimos, agendo as parcelas e atualizo seu plano de quitação imediatamente.")
    else:
        lp = plan["loan_plan"]
        snap = plan["snapshot"]
        h = plan["health"]
        lines.append(f"**Diagnóstico da sua Assistente Financeira (Nota {h['score']}/100 · {h['grade']}):**")
        lines.append(f"- **Renda mensal estimada:** {_brl(snap['expected_income'])} | **Contas fixas:** {_brl(snap['fixed_bills'])} | **Empréstimos:** {_brl(snap['total_debt'])} ({_brl(snap['total_debt_min'])}/mês)")
        if lp["priority_loan"]:
            pl = lp["priority_loan"]
            lines.append(f"- **Estratégia de quitação ({lp['strategy'].title()}):** ataque primeiro **{pl['name']}** ({pl['interest_rate_monthly']}% a.m. ≈ {pl['interest_rate_annual']}% a.a.).")
            if lp["recommended_extra_monthly"] > 0:
                lines.append(
                    f"- Direcionando **{_brl(lp['recommended_extra_monthly'])}/mês** de amortização extra, você quita em **{lp['ai_months']} meses** (previsão {lp['debt_free_label']}), economizando **{_brl(lp['interest_saved'])}** em juros e **{lp['months_saved']} mês(es)**!"
                )
            lines.append(f"- **Investir ou quitar?** {lp['verdict']}")
        else:
            lines.append(f"- **Sem empréstimos cadastrados.** {lp['verdict']}")
        lines.append("\n💡 *Dica: você pode me contar sua vida em texto livre — por exemplo: \"Ganho R$ 5.500 dia 5, tenho um empréstimo no Nubank de R$ 10.000 pagando R$ 620 a 3,5% a.m. em 24x e pago R$ 1.500 de aluguel dia 10\" — e eu monto e executo todo o cadastro e o plano para você!*")

    return "\n".join(lines), actions


@router.post("/assistant")
def assistant_converse(request: Request, payload: AssistantMessageRequest):
    enforce_rate_limit(request, "finance-ai-assistant", limit=20, window_seconds=60)
    data = ledger()
    today_dt = _today()
    plan = build_master_plan(data, today_dt)

    if gemini_service.client is not None and gemini_service.types is not None:
        try:
            context = {
                "today": today_dt.isoformat(),
                "accounts": [{"id": a["id"], "name": a["name"], "type": a.get("type", "checking")} for a in data.get("accounts", []) if not a.get("archived")],
                "debts": data.get("debts", []),
                "goals": data.get("goals", []),
                "investments_count": len(data.get("investments", [])),
                "master_plan": plan,
            }
            history_str = "\n".join(
                f"{'Usuário' if t.role == 'user' else 'Assistente'}: {t.text}" for t in payload.history[-8:]
            )
            prompt = f"""Você é a Assistente Financeira Pessoal completa do usuário dentro do app Dinheiro (especialista em finanças pessoais brasileiras, quitação de empréstimos, orçamento, reserva de emergência, salário e investimentos).

Seu papel:
1. Ouvir o que o usuário conta sobre a vida financeira (salário, empréstimos, dívidas, contas fixas, objetivos, dúvidas) e responder em português do Brasil com cálculos exatos, clareza e empatia.
2. Sempre que o usuário informar novos dados (salário, empréstimos, contas fixas, gastos, metas, investimentos, despesas sazonais, preferências) OU pedir para você organizar/criar o plano no app, gere ações estruturadas em `actions` para que ele confirme e execute em 1 clique!

Tipos de ações suportados em `actions` (todos os valores monetários em CENTAVOS inteiros, ex.: R$ 1.200,00 = 120000):
- `create_debt`: payload = {{ "name", "loan_type" ("pessoal"|"consignado"|"financiamento"|"cartao"|"familiar"|"outro"), "balance", "original_amount", "interest_rate_monthly" (float % a.m.), "min_payment", "total_installments" (int|null), "paid_installments" (int), "due_day" (1-31), "creditor", "schedule_in_agenda": true }}
- `create_plan`: payload = {{ "description", "category", "kind" ("entrada"|"fixo"|"variável"), "day" ("YYYY-MM-DD"), "amount", "months" (1-120), "estimated" (bool) }}
- `create_entry`: payload = {{ "description", "category", "kind" ("entrada"|"fixo"|"variável"), "day" ("YYYY-MM-DD"), "amount" }}
- `create_goal`: payload = {{ "name", "target", "current", "deadline" ("YYYY-MM-DD"|null) }}
- `set_budget`: payload = {{ "category", "month" ("{today_dt.isoformat()[:7]}"), "amount", "rollover": true }}
- `create_investment`: payload = {{ "name", "asset_class" ("renda_fixa"|"tesouro"|"acoes"|"fiis"|"etfs"|"cripto"|"previdencia"|"outros"), "quantity", "avg_price", "current_price", "annual_yield_pct" }}
- `create_sinking_fund`: payload = {{ "name", "target_amount", "saved_amount", "due_date" ("YYYY-MM-DD"), "recurrence" ("annual"|"semiannual"|"once") }}
- `update_profile`: payload = {{ "monthly_net_income", "salary_days": [5], "primary_focus" ("quitar_dividas"|"reserva"|"investir"|"equilibrado"), "strategy" ("avalanche"|"snowball"), "notes" }}

Se o usuário estiver apenas fazendo uma pergunta consultiva (sem novos dados para cadastrar), retorne `actions: []`.

Contexto atual real do usuário:
<contexto>
{json.dumps(context, ensure_ascii=False)}
</contexto>

Histórico recente:
{history_str or "(início)"}

Mensagem atual do usuário:
{payload.message}"""

            response = gemini_service.client.models.generate_content(
                model=gemini_service.GEMINI_MODEL,
                contents=prompt,
                config=gemini_service.types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_GeminiAssistantOutput,
                    temperature=0.25,
                ),
            )
            parsed = getattr(response, "parsed", None)
            if parsed is None and getattr(response, "text", None):
                parsed = _GeminiAssistantOutput.model_validate_json(response.text)
            elif parsed is not None and not isinstance(parsed, _GeminiAssistantOutput):
                parsed = _GeminiAssistantOutput.model_validate(parsed)
            if parsed is not None:
                return {
                    "reply": parsed.reply,
                    "actions": [a.model_dump(mode="json") for a in parsed.actions],
                    "source": "gemini",
                }
        except Exception:
            logger.exception("Falha na Assistente IA Gemini; usando motor local.")

    reply, actions = _extract_local_actions(payload.message, plan, today_dt)
    return {
        "reply": reply,
        "actions": [a.model_dump(mode="json") for a in actions],
        "source": "local",
    }


@router.post("/apply-actions")
def apply_assistant_actions(payload: ApplyActionsRequest):
    """Execute user-confirmed AI actions atomically in the ledger."""
    today_dt = _today()

    def execute(read, write):
        accounts_map = read("accounts", None)
        active_accounts = [aid for aid, a in accounts_map.items() if not a.get("archived")]
        default_acc = active_accounts[0] if active_accounts else None
        existing_profile = read("assistant_profile", "main") or AssistantProfile().model_dump()

        results = []
        for action in payload.actions:
            p = dict(action.payload or {})
            if action.type == "update_profile":
                merged = {**existing_profile, **{k: v for k, v in p.items() if v is not None}}
                validated = AssistantProfile.model_validate(merged).model_dump(mode="json")
                write("assistant_profile", "main", validated)
                existing_profile = validated
                results.append({"id": action.id, "type": action.type, "status": "ok"})

            elif action.type == "create_debt":
                if default_acc and p.get("schedule_in_agenda") and not p.get("account"):
                    p["account"] = default_acc
                debt = Debt.model_validate(p)
                key = token_hex(10)
                debt_data = debt.model_dump(mode="json", exclude={"schedule_in_agenda", "account"}, exclude_none=True)
                if not debt_data.get("original_amount"):
                    debt_data["original_amount"] = max(debt.balance, debt.min_payment)
                if debt.schedule_in_agenda and debt.balance > 0:
                    due_d = min(debt.due_day or today_dt.day, 28)
                    first_day = date(today_dt.year, today_dt.month, due_d)
                    if first_day < today_dt:
                        ny, nm = divmod(today_dt.year * 12 + today_dt.month, 12)
                        first_day = date(ny, nm + 1, due_d)
                    rem_m = (
                        max(1, debt.total_installments - debt.paid_installments)
                        if debt.total_installments
                        else min(60, max(1, (debt.balance + debt.min_payment - 1) // debt.min_payment))
                    )
                    plan_key = token_hex(10)
                    plan_obj = Plan(
                        description=f"Parcela · {debt.name}",
                        category="Empréstimos",
                        kind="fixo",
                        day=first_day,
                        amount=debt.min_payment,
                        months=min(120, rem_m),
                        method="debit",
                        account=debt.account if debt.account in active_accounts else default_acc,
                        tags=["emprestimo"],
                    )
                    write("plans", plan_key, {"rows": build_plan_installments(plan_obj, plan_obj.months)})
                    debt_data["plan_id"] = plan_key
                write("debts", key, debt_data)
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_plan":
                if not p.get("account") and p.get("method", "debit") == "debit" and default_acc:
                    p["account"] = default_acc
                if not p.get("day"):
                    p["day"] = today_dt.isoformat()
                plan_obj = Plan.model_validate(p)
                key = token_hex(10)
                write("plans", key, {"rows": build_plan_installments(plan_obj, plan_obj.months)})
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_entry":
                if not p.get("account"):
                    if not default_acc:
                        raise HTTPException(409, "Cadastre ao menos uma conta ativa antes de lançar movimentações.")
                    p["account"] = default_acc
                if not p.get("day"):
                    p["day"] = today_dt.isoformat()
                entry_obj = Entry.model_validate(p)
                key = token_hex(10)
                write("entries", key, entry_obj.model_dump(mode="json", exclude_none=True))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_goal":
                goal_obj = Goal.model_validate(p)
                key = token_hex(10)
                write("goals", key, goal_obj.model_dump(mode="json"))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "set_budget":
                if not p.get("month"):
                    p["month"] = today_dt.isoformat()[:7]
                budget_obj = Budget.model_validate(p)
                key = hashlib.sha256(f"{budget_obj.month}/{budget_obj.category.casefold()}".encode()).hexdigest()
                write("budgets", key, budget_obj.model_dump())
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_investment":
                inv_obj = Investment.model_validate(p)
                key = token_hex(10)
                write("investments", key, {**inv_obj.model_dump(mode="json", exclude_none=True), "dividends": []})
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_sinking_fund":
                sf_obj = SinkingFund.model_validate(p)
                key = token_hex(10)
                write("sinking_funds", key, sf_obj.model_dump(mode="json", exclude_none=True))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

        return {"applied": len(results), "results": results}

    return atomic(local_enabled(), execute)

