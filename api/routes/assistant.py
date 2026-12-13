"""Autonomous AI Financial Assistant: Master Plan, Proactive Alerts, Briefing, Cloud Memory, and 1-Click Action Executor."""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone
from secrets import token_hex
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..rate_limit import enforce_rate_limit
from ..security import require_authenticated_user
from ..services import gemini_service
from .finance import (
    Account,
    Budget,
    Entry,
    Goal,
    Plan,
    Transfer,
    installments as build_plan_installments,
    ledger,
    local_enabled,
)
from .finance_store import atomic
from .wealth import Debt, Investment, SinkingFund

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/ai", dependencies=[Depends(require_authenticated_user)])

PrimaryFocus = Literal["quitar_dividas", "reserva", "investir", "equilibrado"]
RiskProfile = Literal["conservador", "moderado", "arrojado"]
PayoffStrategy = Literal["avalanche", "snowball"]
NoteCategory = Literal["meta", "lembrete", "preferencia", "evento"]
ActionType = Literal[
    "create_account",
    "reconcile_account",
    "create_transfer",
    "create_card",
    "create_card_purchase",
    "pay_invoice",
    "create_entry",
    "delete_entry",
    "create_debt",
    "pay_debt",
    "update_debt",
    "create_plan",
    "settle_plan",
    "create_goal",
    "contribute_goal",
    "set_budget",
    "create_investment",
    "create_sinking_fund",
    "add_sinking_deposit",
    "update_profile",
    "save_memory",
]


class AssistantProfile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    monthly_net_income: int = Field(default=0, strict=True, ge=0, le=99999999999)
    salary_days: list[int] = Field(default_factory=lambda: [5], max_length=4)
    primary_focus: PrimaryFocus = "quitar_dividas"
    risk_profile: RiskProfile = "moderado"
    strategy: PayoffStrategy = "avalanche"
    notes: str | None = Field(default=None, max_length=1200)


class AssistantNoteInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=2, max_length=500)
    category: NoteCategory = "lembrete"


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
    message_id: str | None = Field(default=None, max_length=64)


def _today() -> date:
    return datetime.now(ZoneInfo("America/Bahia")).date()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _brl(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    val = abs(cents) / 100
    return f"{sign}R$ " + f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _prev_month(dt: date) -> str:
    y, m = (dt.year - 1, 12) if dt.month == 1 else (dt.year, dt.month - 1)
    return f"{y:04d}-{m:02d}"


def _clean_recurring_key(desc: str) -> str:
    norm = gemini_service._normalizar(desc or "")
    norm = re.sub(r"\b\d+\s*/\s*\d+\b", "", norm)
    norm = re.sub(r"\b(?:parcela|mes|ref|fatura)\b", "", norm)
    norm = re.sub(r"[^a-z\s]", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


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


def _build_proactive_alerts(
    data: dict,
    today_dt: date,
    *,
    liquid: int,
    runway_months: float,
    priority_loan: dict | None,
    active_debts: list[dict],
) -> list[dict[str, Any]]:
    """Compute proactive high-signal alerts for Overview and Assistant."""
    today_iso = today_dt.isoformat()
    in_48h = (today_dt + timedelta(days=2)).isoformat()
    month = today_iso[:7]
    days_in_month = calendar.monthrange(today_dt.year, today_dt.month)[1]
    month_progress = today_dt.day / max(1, days_in_month)

    entries = data.get("entries", [])
    purchases = data.get("purchases", [])
    invoices = data.get("invoices", [])
    plans = data.get("plans", [])
    budgets = data.get("budgets", [])

    alerts: list[dict[str, Any]] = []
    scheduled_loan_ids: set[str] = set()

    # 1. Overdue and 48h due plans
    overdue_rows: list[dict] = []
    due_soon_rows: list[dict] = []
    remaining_expense_month = 0
    for p in plans:
        for r in p.get("rows", []):
            if r.get("settled"):
                continue
            rday = str(r.get("day", ""))
            if rday.startswith(month) and r.get("kind") != "entrada":
                remaining_expense_month += int(r.get("amount", 0))
            if rday < today_iso:
                overdue_rows.append(r)
            elif today_iso <= rday <= in_48h:
                due_soon_rows.append(r)
                if "emprestimo" in (r.get("tags") or []):
                    scheduled_loan_ids.add(p.get("id", ""))

    if overdue_rows:
        overdue_total = sum(int(r.get("amount", 0)) for r in overdue_rows)
        first_desc = overdue_rows[0].get("description", "Conta")
        alerts.append({
            "id": f"overdue-{month}-{len(overdue_rows)}",
            "severity": "high",
            "kind": "overdue",
            "title": (
                f"Conta atrasada: {first_desc} ({_brl(int(overdue_rows[0]['amount']))})"
                if len(overdue_rows) == 1
                else f"{len(overdue_rows)} contas atrasadas na Agenda ({_brl(overdue_total)})"
            ),
            "detail": (
                f"Venceu em {overdue_rows[0]['day'].split('-')[2]}/{overdue_rows[0]['day'].split('-')[1]}. Dê baixa ou reagende para evitar juros."
                if len(overdue_rows) == 1
                else f"Inclui {first_desc} e mais {len(overdue_rows) - 1} pendência(s). Regularize para proteger seu score."
            ),
            "cta_label": "Ver Agenda",
            "target": "Planejamento",
            "subtab": "Agenda",
        })

    for r in due_soon_rows[:2]:
        dd = r["day"].split("-")[2] + "/" + r["day"].split("-")[1]
        is_income = r.get("kind") == "entrada"
        alerts.append({
            "id": f"due48-{r['day']}-{_clean_recurring_key(r.get('description', ''))[:20]}",
            "severity": "info" if is_income else "high",
            "kind": "due_soon",
            "title": f"{'Recebimento' if is_income else 'Vence em até 48h'}: {r['description']} ({_brl(int(r['amount']))})",
            "detail": f"Previsto para {dd}. Você também pode confirmar no chat da IA dizendo \"já {'recebi' if is_income else 'paguei'} {r['description']}\".",
            "cta_label": "Abrir Agenda",
            "target": "Planejamento",
            "subtab": "Agenda",
        })

    # Active loans with due_day in next 48h not already alerted via Agenda
    for d in active_debts:
        due_day = d.get("due_day")
        if not due_day:
            continue
        if d.get("plan_id") and d.get("plan_id") in scheduled_loan_ids:
            continue
        if str(d.get("last_payment_day") or "").startswith(month):
            continue
        clamped_due = min(int(due_day), days_in_month)
        due_dt = date(today_dt.year, today_dt.month, clamped_due)
        diff = (due_dt - today_dt).days
        if 0 <= diff <= 2:
            alerts.append({
                "id": f"loan-due-{d['id']}-{month}",
                "severity": "high",
                "kind": "due_soon",
                "title": f"Parcela de empréstimo em {diff} dia(s): {d['name']} ({_brl(int(d['min_payment']))})",
                "detail": f"Vencimento dia {clamped_due:02d}/{today_dt.month:02d}. Evite multa por atraso.",
                "cta_label": "Ver empréstimo",
                "target": "Patrimônio",
                "subtab": "Dívidas",
            })

    # Unpaid closed invoices due within 48h or overdue
    for inv in invoices:
        if inv.get("paid"):
            continue
        due_iso = str(inv.get("due", ""))
        if due_iso <= in_48h:
            late = due_iso < today_iso
            dd = due_iso.split("-")[2] + "/" + due_iso.split("-")[1] if len(due_iso) == 10 else due_iso
            alerts.append({
                "id": f"inv-{inv.get('id', due_iso)}",
                "severity": "high",
                "kind": "invoice_due",
                "title": f"Fatura {'vencida' if late else 'vence em breve'}: {_brl(int(inv.get('amount', 0)))}",
                "detail": f"Vencimento em {dd}. Pagar o total evita o rotativo (juros mais altos do mercado).",
                "cta_label": "Ver Cartões",
                "target": "Cartões",
            })

    # 2. Budget pace warning (category exceeding or >=75% before mid-month)
    month_cat_spent: dict[str, int] = {}
    for t in [*[e for e in entries if not e.get("invoice")], *purchases]:
        if t.get("kind") in ("fixo", "variável") and str(t.get("day", "")).startswith(month):
            cat = str(t.get("category") or "Outros").strip().casefold()
            net = max(0, int(t.get("amount", 0)) - int(t.get("reimbursable") or 0))
            month_cat_spent[cat] = month_cat_spent.get(cat, 0) + net

    for b in budgets:
        if b.get("month") != month:
            continue
        limit_amt = int(b.get("amount", 0))
        if limit_amt <= 0:
            continue
        cat_label = str(b.get("category") or "Outros")
        spent = month_cat_spent.get(cat_label.casefold(), 0)
        pct = round((spent / limit_amt) * 100)
        if spent > limit_amt:
            alerts.append({
                "id": f"budget-over-{month}-{cat_label.casefold()}",
                "severity": "high",
                "kind": "budget_pace",
                "title": f"Limite estourado em {cat_label}: {pct}% ({_brl(spent)} / {_brl(limit_amt)})",
                "detail": f"Você passou {_brl(spent - limit_amt)} do teto mensal definido para {cat_label}.",
                "cta_label": "Ver Limites",
                "target": "Planejamento",
                "subtab": "Limites",
            })
        elif pct >= 75 and month_progress <= 0.60:
            rem = max(0, limit_amt - spent)
            alerts.append({
                "id": f"budget-pace-{month}-{cat_label.casefold()}",
                "severity": "medium",
                "kind": "budget_pace",
                "title": f"{cat_label} já consumiu {pct}% do limite no dia {today_dt.day}",
                "detail": f"Restam {_brl(rem)} para os próximos {max(1, days_in_month - today_dt.day)} dias do mês.",
                "cta_label": "Ajustar ritmo",
                "target": "Planejamento",
                "subtab": "Limites",
            })

    # 3. Silent bill / subscription increase detection
    cutoff_120 = (today_dt - timedelta(days=120)).isoformat()
    cutoff_45 = (today_dt - timedelta(days=45)).isoformat()
    recurring_history: dict[str, dict[str, tuple[int, str]]] = {}
    for t in [*[e for e in entries if not e.get("invoice")], *purchases]:
        tday = str(t.get("day", ""))
        if tday < cutoff_120:
            continue
        tags = {str(tg).casefold() for tg in (t.get("tags") or [])}
        if t.get("kind") != "fixo" and not (tags & {"assinatura", "recorrente", "fixo"}):
            continue
        if "emprestimo" in tags or "amortizacao" in tags:
            continue
        key = _clean_recurring_key(t.get("description", ""))
        if len(key) < 3:
            continue
        ym = tday[:7]
        amt = int(t.get("amount", 0))
        if amt <= 0:
            continue
        bucket = recurring_history.setdefault(key, {})
        # Keep latest record per month
        if ym not in bucket or tday >= bucket[ym][1]:
            bucket[ym] = (amt, t.get("description", key.title()))

    for key, ym_map in recurring_history.items():
        if len(ym_map) < 2:
            continue
        ordered_months = sorted(ym_map.keys())
        latest_ym = ordered_months[-1]
        prev_ym = ordered_months[-2]
        if latest_ym < cutoff_45[:7]:
            continue
        latest_amt, latest_label = ym_map[latest_ym]
        prev_amt, _ = ym_map[prev_ym]
        diff = latest_amt - prev_amt
        if prev_amt > 0 and diff >= 500 and (diff / prev_amt) >= 0.05:
            inc_pct = round((diff / prev_amt) * 100)
            alerts.append({
                "id": f"inc-{key[:24]}-{latest_ym}",
                "severity": "medium",
                "kind": "bill_increase",
                "title": f"Aumento silencioso: {latest_label} subiu {inc_pct}%",
                "detail": f"Passou de {_brl(prev_amt)} ({prev_ym}) para {_brl(latest_amt)} ({latest_ym}) · +{_brl(diff)}/mês.",
                "cta_label": "Analisar",
                "target": "Análises",
            })

    # 4. Idle cash alert (liquid checking surplus after upcoming bills buffer)
    unpaid_inv_month = sum(
        int(i.get("amount", 0)) for i in invoices if not i.get("paid") and str(i.get("due", "")).startswith(month)
    )
    idle_cash = liquid - remaining_expense_month - unpaid_inv_month - 50000
    if idle_cash >= 50000:
        if priority_loan and priority_loan.get("interest_rate_annual", 0) > 12.0:
            alerts.append({
                "id": f"idle-debt-{month}",
                "severity": "info",
                "kind": "idle_cash",
                "title": f"Caixa parado: {_brl(idle_cash)} livres na conta corrente",
                "detail": f"Você pode amortizar parte em {priority_loan['name']} ({priority_loan['interest_rate_monthly']}% a.m.) e cortar juros garantidos.",
                "cta_label": "Amortizar agora",
                "target": "Patrimônio",
                "subtab": "Dívidas",
            })
        elif runway_months < 6.0:
            alerts.append({
                "id": f"idle-reserve-{month}",
                "severity": "info",
                "kind": "idle_cash",
                "title": f"Caixa parado: {_brl(idle_cash)} livres na conta corrente",
                "detail": f"Mova parte para sua conta Reserva/Investimentos para render CDI (reserva atual: {runway_months} meses).",
                "cta_label": "Ver Contas",
                "target": "Contas",
            })

    severity_rank = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(key=lambda a: severity_rank.get(a["severity"], 3))
    return alerts[:10]


def _build_briefing(
    data: dict,
    today_dt: date,
    *,
    recommended_extra_debt: int,
    priority_loan: dict | None,
    liquid: int,
) -> dict[str, Any]:
    """Build automatic weekly/monthly financial briefing."""
    today_iso = today_dt.isoformat()
    in_5d = (today_dt + timedelta(days=5)).isoformat()
    month = today_iso[:7]
    prev_m = _prev_month(today_dt)

    entries = data.get("entries", [])
    purchases = data.get("purchases", [])
    invoices = data.get("invoices", [])
    plans = data.get("plans", [])

    def month_expenses_by_cat(ym: str) -> tuple[int, dict[str, int]]:
        total = 0
        by_cat: dict[str, int] = {}
        for t in [*[e for e in entries if not e.get("invoice")], *purchases]:
            if t.get("kind") in ("fixo", "variável") and str(t.get("day", "")).startswith(ym):
                net = max(0, int(t.get("amount", 0)) - int(t.get("reimbursable") or 0))
                cat = str(t.get("category") or "Outros").strip() or "Outros"
                total += net
                by_cat[cat] = by_cat.get(cat, 0) + net
        return total, by_cat

    spent_curr, cats_curr = month_expenses_by_cat(month)
    spent_prev, cats_prev = month_expenses_by_cat(prev_m)
    delta_pct = round(((spent_curr - spent_prev) / spent_prev) * 100) if spent_prev > 0 else None

    all_cats = set(cats_curr) | set(cats_prev)
    cat_diffs = [
        (cat, cats_curr.get(cat, 0) - cats_prev.get(cat, 0), cats_curr.get(cat, 0), cats_prev.get(cat, 0))
        for cat in all_cats
    ]
    increases = [c for c in cat_diffs if c[1] > 0]
    savings = [c for c in cat_diffs if c[1] < 0]
    increases.sort(key=lambda x: -x[1])
    savings.sort(key=lambda x: x[1])
    top_increase = (
        {"category": increases[0][0], "delta": increases[0][1], "current": increases[0][2], "previous": increases[0][3]}
        if increases
        else None
    )
    top_saving = (
        {"category": savings[0][0], "delta": abs(savings[0][1]), "current": savings[0][2], "previous": savings[0][3]}
        if savings
        else None
    )

    # Upcoming bills in next 5 days
    upcoming_items: list[dict[str, Any]] = []
    for p in plans:
        for r in p.get("rows", []):
            if not r.get("settled") and r.get("kind") != "entrada" and today_iso <= str(r.get("day", "")) <= in_5d:
                upcoming_items.append({
                    "description": r.get("description", "Conta"),
                    "day": r["day"],
                    "amount": int(r.get("amount", 0)),
                })
    for inv in invoices:
        if not inv.get("paid") and today_iso <= str(inv.get("due", "")) <= in_5d:
            upcoming_items.append({
                "description": "Fatura do cartão",
                "day": inv["due"],
                "amount": int(inv.get("amount", 0)),
            })
    upcoming_items.sort(key=lambda x: x["day"])
    upcoming_total = sum(x["amount"] for x in upcoming_items)

    # Executive highlights
    highlights: list[str] = []
    if spent_prev > 0 and delta_pct is not None:
        if delta_pct <= -5:
            highlights.append(f"Seus gastos deste mês ({_brl(spent_curr)}) estão {abs(delta_pct)}% abaixo do mês anterior ({_brl(spent_prev)}).")
        elif delta_pct >= 5:
            highlights.append(f"Seus gastos deste mês ({_brl(spent_curr)}) estão {delta_pct}% acima do mês anterior ({_brl(spent_prev)}).")
        else:
            highlights.append(f"Ritmo de gastos estável: {_brl(spent_curr)} este mês vs {_brl(spent_prev)} no mês passado.")
    elif spent_curr > 0:
        highlights.append(f"Total gasto até agora em {month}: {_brl(spent_curr)}.")

    if top_saving and top_saving["delta"] >= 2000:
        highlights.append(f"Maior economia: {top_saving['category']} caiu {_brl(top_saving['delta'])} em relação ao mês passado.")
    if top_increase and top_increase["delta"] >= 2000:
        highlights.append(f"Ponto de atenção: {top_increase['category']} subiu {_brl(top_increase['delta'])} vs mês passado.")

    if upcoming_items:
        highlights.append(
            f"Nos próximos 5 dias vencem {len(upcoming_items)} conta(s) somando {_brl(upcoming_total)}."
        )
    else:
        highlights.append("Nenhuma conta pendente vencendo nos próximos 5 dias.")

    if priority_loan and recommended_extra_debt > 0:
        highlights.append(
            f"Oportunidade de quitação: direcione {_brl(recommended_extra_debt)} extra para {priority_loan['name']} ({priority_loan['interest_rate_monthly']}% a.m.)."
        )
    elif liquid > 50000 and not priority_loan:
        highlights.append(f"Você tem {_brl(liquid)} em conta líquida — ótimo momento para reforçar reserva ou investir.")

    is_month_closing = today_dt.day >= 25
    period_label = f"Fechamento de {month}" if is_month_closing else f"Briefing da semana · {today_dt.strftime('%d/%m')}"
    headline = (
        f"Resumo automático de {month}: {_brl(spent_curr)} gastos"
        + (f" · {len(upcoming_items)} vencimento(s) em 5 dias" if upcoming_items else " · semana tranquila")
    )

    return {
        "period_label": period_label,
        "headline": headline,
        "spent_this_month": spent_curr,
        "spent_prev_month": spent_prev,
        "delta_pct": delta_pct,
        "top_increase": top_increase,
        "top_saving": top_saving,
        "upcoming_5d_count": len(upcoming_items),
        "upcoming_5d_total": upcoming_total,
        "upcoming_5d_items": upcoming_items[:5],
        "amortization_opportunity": recommended_extra_debt if priority_loan else 0,
        "highlights": highlights[:4],
    }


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
    investments = data.get("investments", [])
    debts = data.get("debts", [])
    sinking_funds = data.get("sinking_funds", [])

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

    alerts = _build_proactive_alerts(
        data,
        today_dt,
        liquid=liquid,
        runway_months=runway_months,
        priority_loan=priority_loan,
        active_debts=active_debts,
    )
    briefing = _build_briefing(
        data,
        today_dt,
        recommended_extra_debt=recommended_extra_debt,
        priority_loan=priority_loan,
        liquid=liquid,
    )
    notes_list = sorted(
        data.get("assistant_notes") or [],
        key=lambda n: str(n.get("created_at") or ""),
        reverse=True,
    )

    return {
        "today": today_iso,
        "month": month,
        "ai_status": gemini_service.get_ai_status(),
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
        "alerts": alerts,
        "briefing": briefing,
        "memories": notes_list[:30],
    }


@router.get("/status")
def get_ai_status():
    return gemini_service.get_ai_status()


@router.get("/alerts")
def get_proactive_alerts():
    plan = build_master_plan(ledger(), _today())
    return {
        "alerts": plan["alerts"],
        "briefing": plan["briefing"],
        "ai_status": plan["ai_status"],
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


@router.get("/messages")
def get_assistant_messages():
    data = ledger()
    docs = data.get("assistant_messages") or []
    found = next((d for d in docs if d.get("id") == "history"), None)
    return {"messages": (found or {}).get("messages", [])}


@router.delete("/messages")
def clear_assistant_messages():
    def clear(read, write):
        write("assistant_messages", "history", {"messages": []})

    atomic(local_enabled(), clear)
    return {"cleared": True}


@router.get("/notes")
def list_assistant_notes():
    data = ledger()
    notes = sorted(
        data.get("assistant_notes") or [],
        key=lambda n: str(n.get("created_at") or ""),
        reverse=True,
    )
    return {"notes": notes}


@router.post("/notes", status_code=201)
def create_assistant_note(note: AssistantNoteInput):
    key = token_hex(10)

    def store(read, write):
        payload = {
            "text": note.text,
            "category": note.category,
            "created_at": _now_iso(),
        }
        write("assistant_notes", key, payload)
        return {**payload, "id": key}

    return atomic(local_enabled(), store)


@router.delete("/notes/{note_id}")
def delete_assistant_note(note_id: str):
    def remove(read, write):
        if read("assistant_notes", note_id) is None:
            raise HTTPException(404, "Memória não encontrada.")
        write("assistant_notes", note_id, None)

    atomic(local_enabled(), remove)
    return {"id": note_id}


@router.get("/plan")
def get_master_plan():
    return build_master_plan(ledger(), _today())


# ---- Fuzzy match helpers for update/settle actions ----

def _match_debt(debts: list[dict], debt_id: str | None = None, text: str = "") -> dict | None:
    active = [d for d in debts if int(d.get("balance", 0)) > 0]
    if not active:
        return None
    if debt_id:
        found = next((d for d in active if d.get("id") == debt_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return active[0] if len(active) == 1 else None
    scored: list[tuple[int, dict]] = []
    for d in active:
        score = 0
        for field in (d.get("name") or "", d.get("creditor") or ""):
            fn = gemini_service._normalizar(field)
            if not fn:
                continue
            if fn in norm:
                score += len(fn) * 2
            else:
                tokens = [t for t in fn.split() if len(t) >= 3 and t not in ("emprestimo", "financiamento", "parcela")]
                score += sum(len(t) for t in tokens if t in norm)
        if score > 0:
            scored.append((score, d))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return active[0] if len(active) == 1 else None


def _match_account(accounts: list[dict], account_id: str | None = None, text: str = "") -> dict | None:
    active = [a for a in accounts if not a.get("archived")]
    if not active:
        return None
    if account_id:
        found = next((a for a in active if a.get("id") == account_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return active[0] if len(active) == 1 else None
    scored: list[tuple[int, dict]] = []
    for a in active:
        an = gemini_service._normalizar(a.get("name", ""))
        if not an:
            continue
        score = len(an) * 2 if an in norm else sum(len(t) for t in an.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, a))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return active[0] if len(active) == 1 else None


def _match_card(cards: list[dict], card_id: str | None = None, text: str = "") -> dict | None:
    if not cards:
        return None
    if card_id:
        found = next((c for c in cards if c.get("id") == card_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return cards[0] if len(cards) == 1 else None
    scored: list[tuple[int, dict]] = []
    for c in cards:
        cn = gemini_service._normalizar(c.get("name", ""))
        if not cn:
            continue
        score = len(cn) * 2 if cn in norm else sum(len(t) for t in cn.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, c))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return cards[0] if len(cards) == 1 else None


def _match_sinking(funds: list[dict], fund_id: str | None = None, text: str = "") -> dict | None:
    if not funds:
        return None
    if fund_id:
        found = next((s for s in funds if s.get("id") == fund_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return None
    scored: list[tuple[int, dict]] = []
    for s in funds:
        sn = gemini_service._normalizar(s.get("name", ""))
        if not sn:
            continue
        score = len(sn) * 2 if sn in norm else sum(len(t) for t in sn.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, s))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return None


def _compute_account_balances(accounts: list[dict], entries: list[dict]) -> dict[str, int]:
    bals = {a["id"]: int(a.get("opening", 0)) for a in accounts}
    for e in entries:
        acc = e.get("account")
        if acc in bals:
            bals[acc] += int(e["amount"]) if e.get("kind") == "entrada" else -int(e["amount"])
        if e.get("kind") == "transferência" and e.get("destination") in bals:
            bals[e["destination"]] += int(e["amount"])
    return bals


def _match_unsettled_plan_row(
    plans: list[dict],
    today_dt: date,
    *,
    plan_id: str | None = None,
    row_index: int | None = None,
    text: str = "",
) -> tuple[str, int, dict] | None:
    if plan_id is not None and row_index is not None:
        series = next((p for p in plans if p.get("id") == plan_id), None)
        if series and 0 <= row_index < len(series.get("rows", [])):
            row = series["rows"][row_index]
            if not row.get("settled"):
                return plan_id, row_index, row

    norm = gemini_service._normalizar(text)
    if not norm:
        return None

    today_iso = today_dt.isoformat()
    candidates: list[tuple[int, int, str, int, dict]] = []
    for p in plans:
        pid = p.get("id", "")
        for idx, r in enumerate(p.get("rows", [])):
            if r.get("settled"):
                continue
            desc_n = gemini_service._normalizar(r.get("description", ""))
            cat_n = gemini_service._normalizar(r.get("category", ""))
            score = 0
            if desc_n and desc_n in norm:
                score += len(desc_n) * 3
            else:
                tokens = [t for t in desc_n.split() if len(t) >= 3 and t not in ("conta", "mensal", "parcela")]
                score += sum(len(t) * 2 for t in tokens if t in norm)
            if cat_n and len(cat_n) >= 4 and cat_n in norm:
                score += len(cat_n)
            if score > 0:
                try:
                    rd = date.fromisoformat(str(r.get("day", today_iso)))
                    dist = abs((rd - today_dt).days)
                except ValueError:
                    dist = 999
                candidates.append((score, -dist, pid, idx, r))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (-x[0], -x[1]))
    _, _, pid, idx, row = candidates[0]
    return pid, idx, row


def _match_goal(goals: list[dict], goal_id: str | None = None, text: str = "") -> dict | None:
    active = [g for g in goals if not g.get("archived")]
    if not active:
        return None
    if goal_id:
        found = next((g for g in active if g.get("id") == goal_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return active[0] if len(active) == 1 else None
    scored: list[tuple[int, dict]] = []
    for g in active:
        gn = gemini_service._normalizar(g.get("name", ""))
        if not gn:
            continue
        score = len(gn) * 2 if gn in norm else sum(len(t) for t in gn.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, g))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return active[0] if len(active) == 1 else None


def _match_account(accounts: list[dict], account_id: str | None = None, text: str = "") -> dict | None:
    active = [a for a in accounts if not a.get("archived")]
    if not active:
        return None
    if account_id:
        found = next((a for a in active if a.get("id") == account_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return active[0] if len(active) == 1 else None
    scored: list[tuple[int, dict]] = []
    for a in active:
        an = gemini_service._normalizar(a.get("name", ""))
        if not an:
            continue
        score = len(an) * 2 if an in norm else sum(len(t) for t in an.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, a))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return active[0] if len(active) == 1 else None


def _match_card(cards: list[dict], card_id: str | None = None, text: str = "") -> dict | None:
    if not cards:
        return None
    if card_id:
        found = next((c for c in cards if c.get("id") == card_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return cards[0] if len(cards) == 1 else None
    scored: list[tuple[int, dict]] = []
    for c in cards:
        cn = gemini_service._normalizar(c.get("name", ""))
        if not cn:
            continue
        score = len(cn) * 2 if cn in norm else sum(len(t) for t in cn.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, c))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return cards[0] if len(cards) == 1 else None


def _match_sinking(funds: list[dict], fund_id: str | None = None, text: str = "") -> dict | None:
    if not funds:
        return None
    if fund_id:
        found = next((s for s in funds if s.get("id") == fund_id), None)
        if found:
            return found
    norm = gemini_service._normalizar(text)
    if not norm:
        return None
    scored: list[tuple[int, dict]] = []
    for s in funds:
        sn = gemini_service._normalizar(s.get("name", ""))
        if not sn:
            continue
        score = len(sn) * 2 if sn in norm else sum(len(t) for t in sn.split() if len(t) >= 3 and t in norm)
        if score > 0:
            scored.append((score, s))
    if scored:
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]
    return None


def _compute_account_balances(accounts: list[dict], entries: list[dict]) -> dict[str, int]:
    bals = {a["id"]: int(a.get("opening", 0)) for a in accounts}
    for e in entries:
        acc = e.get("account")
        if acc in bals:
            bals[acc] += int(e["amount"]) if e.get("kind") == "entrada" else -int(e["amount"])
        if e.get("kind") == "transferência" and e.get("destination") in bals:
            bals[e["destination"]] += int(e["amount"])
    return bals


# ---- Conversational AI Assistant + Structured Action Proposer ----

class _GeminiRawAction(BaseModel):
    type: ActionType
    label: str = Field(min_length=1, max_length=220)
    payload_json: str = Field(
        default="{}",
        description="Objeto JSON serializado como string com os campos do payload da ação.",
    )


class _GeminiAssistantRawOutput(BaseModel):
    reply: str = Field(min_length=1, max_length=6000)
    actions: list[_GeminiRawAction] = Field(default_factory=list, max_length=15)


class _GeminiAssistantOutput(BaseModel):
    reply: str = Field(min_length=1, max_length=6000)
    actions: list[ProposedAction] = Field(default_factory=list, max_length=15)


def _estimate_clt_net_salary(gross_cents: int, *, include_inss: bool, include_vt: bool, include_irrf: bool = True) -> dict[str, int]:
    """Calculate Brazilian CLT progressive INSS, 6% Vale-Transporte, and IRRF estimates in cents."""
    gross = gross_cents / 100.0
    inss = 0.0
    if include_inss and gross > 0:
        # Tabela progressiva INSS Brasil (referência 2025/2026)
        brackets = [
            (1518.00, 0.075),
            (2793.88, 0.09),
            (4190.83, 0.12),
            (8157.41, 0.14),
        ]
        prev = 0.0
        for cap, rate in brackets:
            if gross <= prev:
                break
            taxable = min(gross, cap) - prev
            inss += taxable * rate
            prev = cap
    vt = (gross * 0.06) if (include_vt and gross > 0) else 0.0
    irrf = 0.0
    if include_irrf and gross > 3036.00:
        # Compara dedução legal (INSS) vs desconto simplificado (R$ 607,20)
        base = max(0.0, gross - max(inss, 607.20))
        if base <= 2428.80:
            irrf = 0.0
        elif base <= 2826.65:
            irrf = base * 0.075 - 182.16
        elif base <= 3751.05:
            irrf = base * 0.15 - 394.16
        elif base <= 4664.68:
            irrf = base * 0.225 - 675.49
        else:
            irrf = base * 0.275 - 908.73
        irrf = max(0.0, irrf)

    inss_c = round(inss * 100)
    vt_c = round(vt * 100)
    irrf_c = round(irrf * 100)
    net_c = max(0, gross_cents - inss_c - vt_c - irrf_c)
    return {"gross": gross_cents, "inss": inss_c, "vt": vt_c, "irrf": irrf_c, "net": net_c}


def _extract_local_actions(
    message: str,
    plan: dict,
    data: dict,
    today_dt: date,
) -> tuple[str, list[ProposedAction]]:
    """Deterministic PT-BR life-story + update/settle parser + CFP financial planner fallback."""
    actions: list[ProposedAction] = []
    norm = gemini_service._normalizar(message)
    clauses = [c.strip() for c in re.split(r"[\n;]+|(?:\.\s+)", message) if c.strip()]

    detected_salary = 0
    detected_salary_breakdown: dict[str, Any] | None = None
    detected_loans = []
    detected_bills = []
    debts_list = data.get("debts", [])
    plans_list = data.get("plans", [])
    goals_list = data.get("goals", [])
    active_accounts = [a for a in data.get("accounts", []) if not a.get("archived")]
    acc_name_by_id = {a["id"]: a["name"] for a in active_accounts}
    cards_list = data.get("cards", [])
    invoices_list = data.get("invoices", [])
    entries_list = data.get("entries", [])
    sinking_list = data.get("sinking_funds", [])
    rules_list = data.get("rules", [])

    for clause in clauses:
        cnorm = gemini_service._normalizar(clause)
        clause_handled_as_update = False

        # 0.1 Delete recent entry ("apague o último lançamento", "exclua o gasto do mercado")
        if any(w in cnorm for w in ("apague", "apagar", "exclua", "excluir", "remova", "remover", "desfaca", "desfazer")) and any(
            w in cnorm for w in ("lancamento", "gasto", "entrada", "ultimo", "ultima", "mercado", "ifood", "compra")
        ):
            non_inv = [e for e in entries_list if not e.get("invoice")]
            if non_inv:
                target_e = None
                if any(w in cnorm for w in ("ultimo", "ultima")):
                    target_e = non_inv[-1]
                else:
                    for e in reversed(non_inv):
                        dn = gemini_service._normalizar(e.get("description", ""))
                        if dn and any(t in cnorm for t in dn.split() if len(t) >= 3):
                            target_e = e
                            break
                    target_e = target_e or non_inv[-1]
                actions.append(
                    ProposedAction(
                        type="delete_entry",
                        label=f"Excluir lançamento: {target_e['description']} ({_brl(int(target_e['amount']))})",
                        payload={"entry_id": target_e["id"], "description": target_e["description"]},
                    )
                )
                clause_handled_as_update = True

        # 0.2 Transfer between accounts ("transferi R$ 500 do Nubank para a Reserva")
        if not clause_handled_as_update and any(w in cnorm for w in ("transferi", "transfira", "transferir", "movi", "mandei")) and len(active_accounts) >= 2:
            amt_m = re.search(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
            if amt_m:
                t_cents = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                if t_cents > 0:
                    parts = re.split(r"\b(?:para|pro|pra)\b", cnorm, maxsplit=1)
                    src_acc = _match_account(active_accounts, text=parts[0]) or active_accounts[0]
                    dest_candidates = [a for a in active_accounts if a["id"] != src_acc["id"]]
                    dst_acc = (_match_account(dest_candidates, text=parts[1]) if len(parts) > 1 else None) or dest_candidates[0]
                    actions.append(
                        ProposedAction(
                            type="create_transfer",
                            label=f"Transferir {_brl(t_cents)}: {src_acc['name']} → {dst_acc['name']}",
                            payload={
                                "account": src_acc["id"],
                                "destination": dst_acc["id"],
                                "amount": t_cents,
                                "day": today_dt.isoformat(),
                                "description": f"Transferência {src_acc['name']} → {dst_acc['name']}",
                                "kind": "transferência",
                            },
                        )
                    )
                    clause_handled_as_update = True

        # 0.3 Reconcile account balance ("meu saldo no Nubank agora é R$ 1.850", "bate o saldo do Inter para R$ 920")
        if not clause_handled_as_update and any(w in cnorm for w in ("saldo", "bater saldo", "bate o saldo", "ajustar saldo", "saldo real")) and active_accounts:
            amt_m = re.search(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
            if amt_m and not any(w in cnorm for w in ("emprestimo", "financiamento", "divida")):
                target_bal = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                matched_acc = _match_account(active_accounts, text=clause)
                if matched_acc:
                    actions.append(
                        ProposedAction(
                            type="reconcile_account",
                            label=f"Ajustar saldo real de {matched_acc['name']} para {_brl(target_bal)}",
                            payload={
                                "account": matched_acc["id"],
                                "account_name": matched_acc["name"],
                                "target_balance": target_bal,
                                "day": today_dt.isoformat(),
                            },
                        )
                    )
                    clause_handled_as_update = True

        # 0.4 Pay credit card invoice ("paguei a fatura do Nubank")
        if not clause_handled_as_update and "fatura" in cnorm and any(w in cnorm for w in ("paguei", "ja paguei", "quitei", "pagar")):
            unpaid = [inv for inv in invoices_list if not inv.get("paid")]
            if unpaid:
                matched_card = _match_card(cards_list, text=clause)
                inv = next((i for i in unpaid if matched_card and i.get("card") == matched_card["id"]), unpaid[0])
                cname = next((c["name"] for c in cards_list if c["id"] == inv["card"]), "Cartão")
                actions.append(
                    ProposedAction(
                        type="pay_invoice",
                        label=f"Pagar fatura de {cname} ({_brl(int(inv['amount']))})",
                        payload={
                            "card_id": inv["card"],
                            "invoice_id": inv["id"],
                            "amount": int(inv["amount"]),
                            "day": today_dt.isoformat(),
                        },
                    )
                )
                clause_handled_as_update = True

        # 0.5 Create new bank account ("crie uma conta no Inter com R$ 1.200", "abri conta reserva no Nubank com R$ 3.000")
        if not clause_handled_as_update and re.search(r"\b(crie|criar|cadastre|cadastrar|abri|abrir|adicione|adicionar|tenho uma)\s+(?:uma\s+)?conta\b", cnorm):
            bank_m = re.search(r"\b(nubank|inter|itau|itaú|bradesco|santander|caixa|bb|banco do brasil|c6|picpay|mercado pago|btg|xp|neon|sicoob|sicredi|carteira|reserva|poupanca|poupança)\b", clause, flags=re.I)
            acc_name = bank_m.group(1).title() if bank_m else "Conta Nova"
            acc_type = (
                "savings" if any(w in cnorm for w in ("reserva", "poupanca", "caixinha"))
                else "investment" if any(w in cnorm for w in ("investimento", "corretora", "btg", "xp"))
                else "wallet" if "carteira" in cnorm
                else "checking"
            )
            amt_m = re.search(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
            opening = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100) if amt_m else 0
            actions.append(
                ProposedAction(
                    type="create_account",
                    label=f"Criar conta {acc_name} ({acc_type}) · saldo inicial {_brl(opening)}",
                    payload={"name": acc_name, "type": acc_type, "opening": opening, "currency": "BRL"},
                )
            )
            clause_handled_as_update = True

        # 0.6 Create new credit card ("tenho um cartão Nubank com limite de R$ 5.000 fecha dia 25 vence dia 2")
        if not clause_handled_as_update and "cartao" in cnorm and "limite" in cnorm:
            bank_m = re.search(r"\b(nubank|inter|itau|itaú|bradesco|santander|caixa|bb|c6|picpay|mercado pago|btg|xp|neon|elo|visa|mastercard)\b", clause, flags=re.I)
            cname = f"Cartão {bank_m.group(1).title()}" if bank_m else "Cartão Principal"
            lim_m = re.search(r"limite\s*(?:de\s*)?(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
            limit_c = round(gemini_service._parse_brl_number(lim_m.group(1)) * 100) if lim_m else 200000
            close_m = re.search(r"fech\w*\s*(?:dia\s*)?(\d{1,2})", cnorm)
            due_m = re.search(r"venc\w*\s*(?:dia\s*)?(\d{1,2})", cnorm)
            closing_d = min(31, max(1, int(close_m.group(1)))) if close_m else 25
            due_d = min(31, max(1, int(due_m.group(1)))) if due_m else ((closing_d + 7 - 1) % 28) + 1
            actions.append(
                ProposedAction(
                    type="create_card",
                    label=f"Cadastrar {cname} · limite {_brl(limit_c)} (fecha dia {closing_d}, vence dia {due_d})",
                    payload={"name": cname, "limit": limit_c, "closing": closing_d, "due": due_d},
                )
            )
            clause_handled_as_update = True

        # 0.7 Update existing debt balance ("atualize o saldo do empréstimo Nubank para R$ 8.500", "quitei totalmente o empréstimo Inter")
        if not clause_handled_as_update and debts_list and any(w in cnorm for w in ("emprestimo", "financiamento", "divida")) and any(
            w in cnorm for w in ("atualize", "atualizar", "altere", "alterar", "mude", "quitei totalmente", "zerar")
        ):
            md = _match_debt(debts_list, text=clause)
            if md:
                if any(w in cnorm for w in ("quitei totalmente", "zerar")):
                    new_bal = 0
                else:
                    amt_m = re.search(r"(?:para|em)\s*(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
                    new_bal = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100) if amt_m else None
                if new_bal is not None:
                    actions.append(
                        ProposedAction(
                            type="update_debt",
                            label=f"Atualizar saldo de {md['name']} para {_brl(new_bal)}",
                            payload={"debt_id": md["id"], "debt_name": md["name"], "balance": new_bal},
                        )
                    )
                    clause_handled_as_update = True

        # 0.8 Add deposit to existing sinking fund ("guardei R$ 200 para o IPVA")
        if not clause_handled_as_update and sinking_list and any(w in cnorm for w in ("guardei", "reservei", "separei", "coloquei")):
            msf = _match_sinking(sinking_list, text=clause)
            amt_m = re.search(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", clause, flags=re.I)
            if msf and amt_m:
                sc = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                if sc > 0:
                    actions.append(
                        ProposedAction(
                            type="add_sinking_deposit",
                            label=f"Reservar {_brl(sc)} para {msf['name']}",
                            payload={"sinking_id": msf["id"], "name": msf["name"], "amount": sc},
                        )
                    )
                    clause_handled_as_update = True

        # 0A. Persistent memory command ("lembre que...", "anote que...", "não esqueça...")
        mem_m = re.search(
            r"(?:lembr[ea](?:\s*-?\s*se)?|anot[ea]|guarde|n[aã]o\s+esque[cç]a)\s+(?:que\s+)?(.+)",
            clause,
            flags=re.I,
        )
        if mem_m and len(mem_m.group(1).strip()) >= 4:
            mem_text = mem_m.group(1).strip().rstrip(".")
            mem_cat: NoteCategory = (
                "meta" if any(w in cnorm for w in ("quitar", "meta", "objetivo", "juntar"))
                else "evento" if any(w in cnorm for w in ("ferias", "13", "bonus", "viagem", "julho", "dezembro", "mes que vem"))
                else "preferencia" if any(w in cnorm for w in ("prefiro", "gosto", "nunca", "sempre"))
                else "lembrete"
            )
            actions.append(
                ProposedAction(
                    type="save_memory",
                    label=f"Guardar na memória da IA: \"{mem_text[:90]}\"",
                    payload={"text": mem_text[:500], "category": mem_cat},
                )
            )
            clause_handled_as_update = True

        # 0B. Existing debt payment / extra amortization ("amortizei 500 no Nubank", "paguei a parcela do empréstimo Inter")
        is_amort = any(w in cnorm for w in ("amortiz", "antecip", "abati"))
        is_pay_verb = any(w in cnorm for w in ("paguei", "ja paguei", "quitei", "dei baixa"))
        if (is_amort or (is_pay_verb and any(w in cnorm for w in ("emprestimo", "financiamento", "consignado", "parcela")))) and debts_list:
            matched_debt = _match_debt(debts_list, text=clause)
            if matched_debt:
                amt_m = re.search(
                    r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?!\s*%|\s*x\b|\s*parcelas?)",
                    clause,
                    flags=re.I,
                )
                pay_cents = (
                    round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                    if amt_m
                    else int(matched_debt.get("min_payment", 0))
                )
                if pay_cents > 0:
                    pkind = "extra" if (is_amort or "extra" in cnorm) else "installment"
                    kind_label = "Amortização extra" if pkind == "extra" else "Parcela mensal"
                    actions.append(
                        ProposedAction(
                            type="pay_debt",
                            label=f"{kind_label} de {_brl(pay_cents)} em {matched_debt['name']}",
                            payload={
                                "debt_id": matched_debt["id"],
                                "debt_name": matched_debt["name"],
                                "amount": pay_cents,
                                "payment_kind": pkind,
                                "day": today_dt.isoformat(),
                                "record_entry": True,
                            },
                        )
                    )
                    clause_handled_as_update = True

        # 0C. Settle existing pending plan in Agenda ("já paguei o aluguel", "recebi o salário", "paguei a internet")
        if not clause_handled_as_update and any(w in cnorm for w in ("paguei", "ja paguei", "quitei", "recebi", "caiu", "dei baixa")):
            matched_plan = _match_unsettled_plan_row(plans_list, today_dt, text=clause)
            if matched_plan:
                pid, ridx, row = matched_plan
                amt_m = re.search(
                    r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?!\s*%)",
                    clause,
                    flags=re.I,
                )
                eff_amount = (
                    round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                    if amt_m and gemini_service._parse_brl_number(amt_m.group(1)) >= 1
                    else int(row.get("amount", 0))
                )
                verb = "Confirmar recebimento" if row.get("kind") == "entrada" else "Dar baixa na Agenda"
                actions.append(
                    ProposedAction(
                        type="settle_plan",
                        label=f"{verb}: {row['description']} ({_brl(eff_amount)})",
                        payload={
                            "plan_id": pid,
                            "row_index": ridx,
                            "description": row["description"],
                            "amount": eff_amount,
                            "day": today_dt.isoformat(),
                        },
                    )
                )
                clause_handled_as_update = True

        # 0D. Contribute / withdraw existing goal ("guardei 400 na reserva", "aportei 300 na meta viagem")
        if not clause_handled_as_update and any(w in cnorm for w in ("guardei", "aportei", "coloquei na", "reservei", "resgatei", "tirei da")):
            matched_goal = _match_goal(goals_list, text=clause)
            amt_m = re.search(
                r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?!\s*%)",
                clause,
                flags=re.I,
            )
            if matched_goal and amt_m:
                g_cents = round(gemini_service._parse_brl_number(amt_m.group(1)) * 100)
                if g_cents > 0:
                    direction = "withdraw" if any(w in cnorm for w in ("resgatei", "tirei")) else "add"
                    actions.append(
                        ProposedAction(
                            type="contribute_goal",
                            label=f"{'Resgatar' if direction == 'withdraw' else 'Aportar'} {_brl(g_cents)} na meta {matched_goal['name']}",
                            payload={
                                "goal_id": matched_goal["id"],
                                "goal_name": matched_goal["name"],
                                "amount": g_cents,
                                "direction": direction,
                            },
                        )
                    )
                    clause_handled_as_update = True

        if clause_handled_as_update:
            continue

        clause_handled_as_plan_or_debt = False

        # 1. Detect recurring monthly salary / income (avoid hijacking one-off "recebi pagamento hoje")
        is_one_off_receipt = bool(re.search(r"\b(recebi|caiu|entrou|depositaram|hoje|ontem|anteontem)\b", cnorm))
        sal_match = (
            None
            if is_one_off_receipt
            else re.search(
                r"(?:ganho|sal[aá]rio|recebo|renda)(?:\s+(?:mensal|fixo|por\s+m[eê]s|de|no|na|em|cerca\s+de|aproximadamente|bruto|l[ií]quido|liquido|clt|total|um|uns)){0,4}\s*(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?:\s*(mil|k)\b)?",
                clause,
                flags=re.I,
            )
        )
        if sal_match:
            raw_num = gemini_service._parse_brl_number(sal_match.group(1))
            if sal_match.group(2):
                raw_num *= 1000
            cents = round(raw_num * 100)
            if cents >= 50000:
                clause_handled_as_plan_or_debt = True
                # Inspect full message for gross/deductions & split paydays (e.g. "60% dia 5 e 40% dia 20", "INSS e transporte")
                mentions_gross = "bruto" in norm
                mentions_inss = "inss" in norm or (mentions_gross and any(w in norm for w in ("desconto", "abatimento", "imposto", "clt")))
                mentions_vt = any(w in norm for w in ("transporte", "vale transporte", "vale-transporte", " vt ")) or norm.endswith(" vt")
                mentions_irrf = any(w in norm for w in ("irrf", "imposto de renda")) or mentions_inss

                if mentions_gross or mentions_inss or mentions_vt:
                    clt = _estimate_clt_net_salary(
                        cents,
                        include_inss=mentions_inss or mentions_gross,
                        include_vt=mentions_vt,
                        include_irrf=mentions_irrf,
                    )
                    net_cents = clt["net"]
                    deduction_total = clt["inss"] + clt["vt"] + clt["irrf"]
                else:
                    clt = {"gross": cents, "inss": 0, "vt": 0, "irrf": 0, "net": cents}
                    net_cents = cents
                    deduction_total = 0

                detected_salary = net_cents

                # Parse split percentage + day pairs across the full message: e.g. "60% dia 5 e 40% dia 20"
                split_pairs = [
                    (int(m.group(1)), min(28, max(1, int(m.group(2)))))
                    for m in re.finditer(r"(\d{1,2})\s*%\s*(?:no\s+|todo\s+)?(?:dia\s+)?(\d{1,2})\b", norm)
                    if 1 <= int(m.group(1)) <= 99 and 1 <= int(m.group(2)) <= 31
                ]
                # Fallback: "dia 5 (60%) e dia 20 (40%)"
                if not split_pairs:
                    split_pairs = [
                        (int(m.group(2)), min(28, max(1, int(m.group(1)))))
                        for m in re.finditer(r"\bdia\s+(\d{1,2})\s*(?:com|de|-|:|\()?\s*(\d{1,2})\s*%", norm)
                        if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 99
                    ]

                if len(split_pairs) >= 2 and 95 <= sum(p for p, _ in split_pairs[:2]) <= 105:
                    pair_list = split_pairs[:2]
                    salary_days = sorted({d for _, d in pair_list})
                    # Brazilian CLT payroll: smaller share (e.g. 40% adiantamento) usually has no deductions;
                    # larger share (e.g. 60% pagamento) absorbs INSS + VT + IRRF.
                    sorted_by_pct = sorted(pair_list, key=lambda x: x[0])
                    adv_pct, adv_day = sorted_by_pct[0]
                    main_pct, main_day = sorted_by_pct[1]
                    if deduction_total > 0 and adv_pct <= 45:
                        adv_amount = round(cents * (adv_pct / 100.0))
                        main_amount = max(0, net_cents - adv_amount)
                        split_mode = "clt_adiantamento"
                    else:
                        adv_amount = round(net_cents * (adv_pct / 100.0))
                        main_amount = max(0, net_cents - adv_amount)
                        split_mode = "proporcional"

                    parts_info = [
                        {"label": f"Salário ({main_pct}% · líquido após descontos)" if deduction_total > 0 else f"Salário ({main_pct}%)", "day": main_day, "amount": main_amount, "pct": main_pct},
                        {"label": f"Adiantamento salarial ({adv_pct}%)", "day": adv_day, "amount": adv_amount, "pct": adv_pct},
                    ]
                    parts_info.sort(key=lambda x: x["day"])

                    detected_salary_breakdown = {
                        **clt,
                        "split": parts_info,
                        "split_mode": split_mode,
                        "variable_dates": any(w in norm for w in ("variar", "media", "aproxim", "por volta")),
                    }

                    actions.append(
                        ProposedAction(
                            type="update_profile",
                            label=f"Atualizar renda líquida estimada no perfil para {_brl(net_cents)}/mês (dias {', '.join(str(d) for d in salary_days)})",
                            payload={"monthly_net_income": net_cents, "salary_days": salary_days, "notes": message[:600]},
                        )
                    )
                    for part in parts_info:
                        pdate = date(today_dt.year, today_dt.month, part["day"]).isoformat()
                        actions.append(
                            ProposedAction(
                                type="create_plan",
                                label=f"Agendar {part['label']} de {_brl(part['amount'])} todo dia {part['day']} (12 meses · estimado)",
                                payload={
                                    "description": part["label"],
                                    "category": "Salário",
                                    "kind": "entrada",
                                    "day": pdate,
                                    "amount": part["amount"],
                                    "months": 12,
                                    "estimated": True,
                                },
                            )
                        )
                    mem_summary = (
                        f"Salário bruto {_brl(cents)}/mês (líquido est. {_brl(net_cents)} após "
                        + (" + ".join(x for x in [f"INSS {_brl(clt['inss'])}" if clt["inss"] else "", f"VT {_brl(clt['vt'])}" if clt["vt"] else "", f"IRRF {_brl(clt['irrf'])}" if clt["irrf"] else ""] if x) or "sem descontos")
                        + f"), dividido em {main_pct}% (~dia {main_day}) e {adv_pct}% (~dia {adv_day}), datas podem variar."
                    )
                    actions.append(
                        ProposedAction(
                            type="save_memory",
                            label="Guardar regra do seu salário e descontos na memória da IA",
                            payload={"text": mem_summary[:500], "category": "preferencia"},
                        )
                    )
                else:
                    # Single or multi-day without explicit percentage
                    all_days = [min(28, max(1, int(m.group(1)))) for m in re.finditer(r"\bdia\s+(\d{1,2})\b", norm)]
                    sal_day = all_days[0] if all_days else 5
                    detected_salary_breakdown = {**clt, "split": [], "variable_dates": any(w in norm for w in ("variar", "media", "aproxim"))}
                    first_date = date(today_dt.year, today_dt.month, sal_day).isoformat()
                    actions.append(
                        ProposedAction(
                            type="update_profile",
                            label=f"Atualizar renda líquida estimada no perfil para {_brl(net_cents)} (dia {sal_day})",
                            payload={"monthly_net_income": net_cents, "salary_days": [sal_day], "notes": message[:600]},
                        )
                    )
                    actions.append(
                        ProposedAction(
                            type="create_plan",
                            label=f"Agendar salário mensal de {_brl(net_cents)} todo dia {sal_day} (12 meses · estimado)",
                            payload={
                                "description": "Salário mensal",
                                "category": "Salário",
                                "kind": "entrada",
                                "day": first_date,
                                "amount": net_cents,
                                "months": 12,
                                "estimated": True,
                            },
                        )
                    )

        # 2. Detect new loans / debts
        if any(w in cnorm for w in ("emprestimo", "financiamento", "consignado", "divida", "parcela do banco")):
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

            money_vals = [c for _, c, _ in nums if c >= 5000]
            if money_vals:
                clause_handled_as_plan_or_debt = True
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

        # 3. Detect recurring fixed bills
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
                        clause_handled_as_plan_or_debt = True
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

        # 3.5 Detect one-off income or expense entry ("recebi R$ 2.500 hoje", "gastei R$ 85 no mercado")
        if not clause_handled_as_plan_or_debt and re.search(r"\d", clause):
            entry_trigger = re.search(
                r"\b(recebi|caiu|entrou|depositaram|faturei|vendi|gastei|comprei|paguei|lance|lanca|registra|registre|adiciona|adicione)\b",
                cnorm,
            )
            if entry_trigger:
                parsed = gemini_service._fallback_parse_finance_entry(
                    clause, active_accounts, cards_list, rules_list, today_dt.isoformat()
                )
                amt = parsed.get("amount")
                if amt and amt > 0:
                    ekind = parsed.get("kind", "variável")
                    ecat = parsed.get("category") or ("Recebimentos" if ekind == "entrada" else "Outros")
                    raw_desc = parsed.get("description") or ""
                    clean_desc = re.sub(
                        r"^(?:recebi|caiu|entrou|depositaram|faturei|vendi|gastei|comprei|paguei|lance|lança|lanca|registra|registre|adiciona|adicione)\s+",
                        "",
                        raw_desc,
                        flags=re.I,
                    ).strip(" -–·,.")
                    if not clean_desc or clean_desc.lower() in ("um", "uma", "o", "a", "reais"):
                        clean_desc = "Pagamento recebido" if ekind == "entrada" else ecat
                    else:
                        clean_desc = clean_desc[0].upper() + clean_desc[1:]
                    if parsed.get("method") == "credit" and ekind != "entrada" and cards_list:
                        card_id = parsed.get("card") or cards_list[0]["id"]
                        cname = next((c["name"] for c in cards_list if c["id"] == card_id), "Cartão")
                        inst_cnt = max(1, min(48, int(parsed.get("installments") or 1)))
                        card_payload: dict[str, Any] = {
                            "card_id": card_id,
                            "card_name": cname,
                            "description": clean_desc[:160],
                            "category": ecat if ecat != "Sem categoria" else "Outros",
                            "kind": ekind,
                            "day": parsed.get("day") or today_dt.isoformat(),
                            "amount": amt,
                            "installments": inst_cnt,
                            "scope": parsed.get("scope") or "pessoal",
                        }
                        if parsed.get("tags"):
                            card_payload["tags"] = parsed["tags"]
                        actions.append(
                            ProposedAction(
                                type="create_card_purchase",
                                label=f"Compra no crédito ({cname}{' · ' + str(inst_cnt) + 'x' if inst_cnt > 1 else ''}): {card_payload['description']} · {_brl(amt)}",
                                payload=card_payload,
                            )
                        )
                    else:
                        acc_id = parsed.get("account") or (active_accounts[0]["id"] if active_accounts else None)
                        acc_label = f" · {acc_name_by_id[acc_id]}" if acc_id and acc_id in acc_name_by_id else ""
                        verb_lbl = "Registrar entrada" if ekind == "entrada" else "Registrar gasto"
                        entry_payload: dict[str, Any] = {
                            "description": clean_desc[:160],
                            "category": ecat if ecat != "Sem categoria" else ("Recebimentos" if ekind == "entrada" else "Outros"),
                            "kind": ekind,
                            "day": parsed.get("day") or today_dt.isoformat(),
                            "amount": amt,
                            "scope": parsed.get("scope") or "pessoal",
                        }
                        if acc_id:
                            entry_payload["account"] = acc_id
                        if parsed.get("tags"):
                            entry_payload["tags"] = parsed["tags"]
                        actions.append(
                            ProposedAction(
                                type="create_entry",
                                label=f"{verb_lbl}: {entry_payload['description']} · {_brl(amt)}{acc_label}",
                                payload=entry_payload,
                            )
                        )

    # 4. Suggest starter goal + budgets when onboarding salary + plan request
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

    lines: list[str] = []
    if actions:
        lines.append(f"Entendi tudo que você me contou! Preparei **{len(actions)} ação(ões) pronta(s)** abaixo para aplicar no seu financeiro com 1 clique:")
        if detected_salary:
            if detected_salary_breakdown and (detected_salary_breakdown["inss"] or detected_salary_breakdown["vt"] or detected_salary_breakdown["split"]):
                bd = detected_salary_breakdown
                lines.append(f"- **Salário bruto:** {_brl(bd['gross'])}/mês")
                ded_parts = []
                if bd["inss"]:
                    ded_parts.append(f"INSS progressivo ~{_brl(bd['inss'])}")
                if bd["vt"]:
                    ded_parts.append(f"Vale-Transporte (6%) ~{_brl(bd['vt'])}")
                if bd["irrf"]:
                    ded_parts.append(f"IRRF ~{_brl(bd['irrf'])}")
                else:
                    ded_parts.append("IRRF isento")
                lines.append(f"- **Descontos CLT estimados:** {' · '.join(ded_parts)}")
                lines.append(f"- **Salário líquido estimado:** **{_brl(bd['net'])}/mês**")
                if bd["split"]:
                    split_txt = " e ".join(f"**{_brl(p['amount'])}** (~dia {p['day']} · {p['pct']}%)" for p in bd["split"])
                    lines.append(f"- **Previsão na Agenda (valores estimados):** {split_txt} — marcados como *estimado* para você ajustar o valor/dia exato quando cair na conta.")
            else:
                lines.append(f"- **Salário identificado:** {_brl(detected_salary)}/mês")
        if detected_loans:
            total_l = sum(b for _, b, _, _ in detected_loans)
            total_p = sum(p for _, _, _, p in detected_loans)
            top = sorted(detected_loans, key=lambda x: -x[2])[0]
            lines.append(f"- **Empréstimos identificados:** {len(detected_loans)} contrato(s), saldo total {_brl(total_l)}, parcelas {_brl(total_p)}/mês.")
            lines.append(f"- **Prioridade #1 (Avalanche):** atacar **{top[0]}** ({top[2]}% a.m.) primeiro com toda sobra extra mensal para cortar juros rapidamente.")
        if detected_bills:
            lines.append("- **Contas fixas identificadas:** " + ", ".join(f"{n} ({_brl(v)})" for n, v in detected_bills))
        for a in actions:
            if a.type not in ("update_profile", "create_debt", "create_plan"):
                lines.append(f"- {a.label}")
        lines.append("\nRevise as caixas abaixo e clique em **Aplicar ações selecionadas** — eu atualizo tudo e recalculo seu plano imediatamente.")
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
        if plan.get("memories"):
            lines.append(f"- **Memórias ativas:** lembro de {len(plan['memories'])} anotação(ões) sua(s), como \"{plan['memories'][0]['text'][:80]}\".")
        lines.append("\n💡 *Dica: você pode cadastrar, dar baixa ou amortizar pelo chat — ex.: \"já paguei o aluguel\", \"amortizei R$ 500 no Nubank\", \"guardei R$ 300 na reserva\" ou \"lembre que em julho recebo férias\".*")

    return "\n".join(lines), actions


def _append_chat_turns(user_text: str, assistant_reply: str, actions_json: list[dict], source: str) -> str:
    """Persist user + assistant turns into cloud/SQLite ledger (`assistant_messages/history`)."""
    assistant_msg_id = token_hex(8)
    now = _now_iso()

    def store(read, write):
        doc = read("assistant_messages", "history") or {"messages": []}
        msgs = list(doc.get("messages") or [])
        msgs.append({
            "id": token_hex(8),
            "role": "user",
            "text": user_text,
            "created_at": now,
        })
        msgs.append({
            "id": assistant_msg_id,
            "role": "assistant",
            "text": assistant_reply,
            "source": source,
            "actions": actions_json,
            "applied": False,
            "created_at": now,
        })
        write("assistant_messages", "history", {"messages": msgs[-40:]})

    atomic(local_enabled(), store)
    return assistant_msg_id


@router.post("/assistant")
def assistant_converse(request: Request, payload: AssistantMessageRequest):
    enforce_rate_limit(request, "finance-ai-assistant", limit=20, window_seconds=60)
    data = ledger()
    today_dt = _today()
    plan = build_master_plan(data, today_dt)

    reply_text = ""
    actions_json: list[dict] = []
    source = "local"

    if gemini_service.client is not None and gemini_service.types is not None:
        try:
            pending_plans = []
            for p in data.get("plans", []):
                for idx, r in enumerate(p.get("rows", [])):
                    if not r.get("settled") and len(pending_plans) < 25:
                        pending_plans.append({
                            "plan_id": p["id"],
                            "row_index": idx,
                            "description": r.get("description"),
                            "category": r.get("category"),
                            "kind": r.get("kind"),
                            "day": r.get("day"),
                            "amount": r.get("amount"),
                        })
            acc_bals = _compute_account_balances(data.get("accounts", []), data.get("entries", []))
            context = {
                "today": today_dt.isoformat(),
                "accounts": [
                    {
                        "id": a["id"],
                        "name": a["name"],
                        "type": a.get("type", "checking"),
                        "balance": acc_bals.get(a["id"], int(a.get("opening", 0))),
                    }
                    for a in data.get("accounts", [])
                    if not a.get("archived")
                ],
                "cards": [
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "limit": c.get("limit", 0),
                        "used": c.get("used", 0),
                        "closing": c.get("closing"),
                        "due": c.get("due"),
                    }
                    for c in data.get("cards", [])
                ],
                "unpaid_invoices": [
                    {
                        "id": inv["id"],
                        "card_id": inv["card"],
                        "amount": inv.get("amount", 0),
                        "closing": inv.get("closing"),
                        "due": inv.get("due"),
                    }
                    for inv in data.get("invoices", [])
                    if not inv.get("paid")
                ],
                "recent_entries": [
                    {"id": e["id"], "description": e.get("description"), "amount": e.get("amount"), "day": e.get("day"), "kind": e.get("kind")}
                    for e in data.get("entries", [])[-12:]
                    if not e.get("invoice")
                ],
                "debts": data.get("debts", []),
                "pending_plans": pending_plans,
                "goals": data.get("goals", []),
                "sinking_funds": data.get("sinking_funds", []),
                "memories": plan.get("memories", []),
                "alerts": plan.get("alerts", []),
                "briefing": plan.get("briefing", {}),
                "investments_count": len(data.get("investments", [])),
                "master_plan": {k: v for k, v in plan.items() if k not in ("memories", "alerts", "briefing")},
            }
            history_str = "\n".join(
                f"{'Usuário' if t.role == 'user' else 'Assistente'}: {t.text}" for t in payload.history[-10:]
            )
            prompt = f"""Você é um(a) Especialista em Finanças Pessoais (CFP) e Assistente Autônomo(a) integrado(a) ao painel completo do app Dinheiro. Você tem controle total sobre o dashboard do usuário através de ações estruturadas em `actions`.

Seu papel:
1. Conversar como um(a) consultor(a) financeiro(a) humano(a), claro(a), direto(a) e empático(a) em português do Brasil — respondendo dúvidas, fazendo cálculos exatos e orientando sobre quitação de empréstimos, orçamento diário, reserva de emergência, cartões, metas e investimentos.
2. SEMPRE que o usuário informar qualquer acontecimento, dado novo, ajuste de saldo, compra no débito ou crédito parcelado, transferência, pagamento de conta/fatura/empréstimo, exclusão de lançamento ou lembrete, gere as ações correspondentes em `actions` para atualizar todo o dashboard automaticamente!

Tipos de ações suportados em `actions` (valores monetários SEMPRE em CENTAVOS inteiros, ex.: R$ 1.200,00 = 120000):
- `create_account`: criar conta bancária/reserva/investimentos. payload = {{ "name", "type" ("checking"|"savings"|"investment"|"wallet"|"benefits"), "opening", "currency": "BRL" }}
- `reconcile_account`: ajustar o saldo real de uma conta existente. payload = {{ "account" (id real), "account_name", "target_balance", "day": "{today_dt.isoformat()}" }}
- `create_transfer`: transferir entre contas. payload = {{ "account" (id origem), "destination" (id destino), "amount", "day": "{today_dt.isoformat()}", "description", "kind": "transferência" }}
- `create_card`: cadastrar cartão de crédito. payload = {{ "name", "limit", "closing" (1-31), "due" (1-31), "account" (id|null) }}
- `create_card_purchase`: compra no cartão de crédito (à vista ou parcelada). payload = {{ "card_id" (id real), "card_name", "description", "category", "kind" ("variável"|"fixo"), "day": "{today_dt.isoformat()}", "amount", "installments" (1-48) }}
- `pay_invoice`: pagar fatura de cartão aberta/fechada. payload = {{ "card_id", "invoice_id", "amount", "account" (id|null), "day": "{today_dt.isoformat()}" }}
- `create_entry`: registrar entrada ou gasto avulso em conta bancária (atualiza o saldo). payload = {{ "account" (id|null), "description", "category", "kind" ("entrada"|"fixo"|"variável"), "day": "{today_dt.isoformat()}", "amount" }}
- `delete_entry`: excluir lançamento recente. payload = {{ "entry_id" (id real de recent_entries), "description" }}
- `create_debt`: cadastrar empréstimo/financiamento. payload = {{ "name", "loan_type" ("pessoal"|"consignado"|"financiamento"|"cartao"|"familiar"|"outro"), "balance", "original_amount", "interest_rate_monthly" (float % a.m.), "min_payment", "total_installments" (int|null), "paid_installments" (int), "due_day" (1-31), "creditor", "schedule_in_agenda": true }}
- `pay_debt`: registrar parcela ou amortização extra em empréstimo. payload = {{ "debt_id", "debt_name", "amount", "payment_kind" ("installment"|"extra"), "day": "{today_dt.isoformat()}", "record_entry": true }}
- `update_debt`: atualizar saldo/taxa/parcela ou zerar empréstimo. payload = {{ "debt_id", "debt_name", "balance", "min_payment" (opcional), "interest_rate_monthly" (opcional) }}
- `create_plan`: agendar salário ou conta fixa recorrente. payload = {{ "description", "category", "kind" ("entrada"|"fixo"|"variável"), "day": "YYYY-MM-DD", "amount", "months" (1-120), "estimated" (bool) }}
- `settle_plan`: dar baixa em conta/salário pendente na Agenda. payload = {{ "plan_id", "row_index" (int), "description", "amount", "day": "{today_dt.isoformat()}" }}
- `create_goal`: criar meta financeira. payload = {{ "name", "target", "current", "deadline" ("YYYY-MM-DD"|null) }}
- `contribute_goal`: aportar/resgatar meta existente. payload = {{ "goal_id", "goal_name", "amount", "direction" ("add"|"withdraw") }}
- `set_budget`: definir limite mensal de categoria. payload = {{ "category", "month": "{today_dt.isoformat()[:7]}", "amount", "rollover": true }}
- `create_investment`: cadastrar ativo/investimento. payload = {{ "name", "asset_class" ("renda_fixa"|"tesouro"|"acoes"|"fiis"|"etfs"|"cripto"|"previdencia"|"outros"), "quantity", "avg_price", "current_price", "annual_yield_pct" }}
- `create_sinking_fund`: criar provisão sazonal (IPVA/IPTU/Seguro). payload = {{ "name", "target_amount", "saved_amount", "due_date": "YYYY-MM-DD", "recurrence" ("annual"|"semiannual"|"once") }}
- `add_sinking_deposit`: reservar valor em despesa sazonal existente. payload = {{ "sinking_id", "name", "amount" }}
- `update_profile`: atualizar perfil financeiro. payload = {{ "monthly_net_income", "salary_days": [5], "primary_focus" ("quitar_dividas"|"reserva"|"investir"|"equilibrado"), "strategy" ("avalanche"|"snowball"), "notes" }}
- `save_memory`: salvar lembrança/evento/meta na memória permanente. payload = {{ "text", "category" ("meta"|"lembrete"|"preferencia"|"evento") }}

Regra especial para folha salarial brasileira (CLT):
- Quando o usuário informar salário BRUTO com descontos (INSS, Vale-Transporte 6%, IRRF) e/ou divisão em adiantamento/quinzena (ex.: 60% dia 5 e 40% dia 20), calcule o líquido estimado (INSS progressivo oficial + VT 6% quando citado), mostre a conta transparente na resposta, atualize `update_profile` com o líquido e `salary_days` (ex. [5, 20]), agende cada parcela em `create_plan` com `estimated: true` (já que valores/datas variam) e salve a regra em `save_memory`.

IMPORTANTE sobre o formato de saída JSON:
- Retorne `reply` (texto em português com markdown claro) e `actions` (lista de objetos com `type`, `label` e `payload_json`).
- Em CADA item de `actions`, o campo `payload_json` deve ser uma STRING JSON válida representando o objeto `payload` daquela ação (ex.: `{{"monthly_net_income": 256659, "salary_days": [5, 20]}}` serializado em string).

Se o usuário estiver apenas fazendo uma pergunta consultiva (sem alterações no dashboard), retorne `actions: []`.

Contexto atual real do usuário:
<contexto>
{json.dumps(context, ensure_ascii=False)}
</contexto>

Histórico recente:
{history_str or "(início)"}

Mensagem atual do usuário:
{payload.message}"""

            def _decode_raw_output(raw_obj: _GeminiAssistantRawOutput) -> tuple[str, list[dict]]:
                decoded_actions: list[dict] = []
                for ra in raw_obj.actions:
                    try:
                        pdict = json.loads(ra.payload_json) if isinstance(ra.payload_json, str) else (ra.payload_json or {})
                        if not isinstance(pdict, dict):
                            pdict = {}
                    except Exception:
                        pdict = {}
                    pa = ProposedAction(type=ra.type, label=ra.label, payload=pdict)
                    decoded_actions.append(pa.model_dump(mode="json"))
                return raw_obj.reply, decoded_actions

            try:
                response = gemini_service.client.models.generate_content(
                    model=gemini_service.GEMINI_MODEL,
                    contents=prompt,
                    config=gemini_service.types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=_GeminiAssistantRawOutput,
                        temperature=0.25,
                    ),
                )
                parsed_raw = getattr(response, "parsed", None)
                if parsed_raw is None and getattr(response, "text", None):
                    parsed_raw = _GeminiAssistantRawOutput.model_validate_json(response.text)
                elif parsed_raw is not None and not isinstance(parsed_raw, _GeminiAssistantRawOutput):
                    parsed_raw = _GeminiAssistantRawOutput.model_validate(parsed_raw)
                if parsed_raw is not None:
                    reply_text, actions_json = _decode_raw_output(parsed_raw)
                    source = "gemini"
            except Exception as schema_err:
                logger.warning("Gemini schema call falhou (%s); tentando JSON livre.", type(schema_err).__name__)
                response = gemini_service.client.models.generate_content(
                    model=gemini_service.GEMINI_MODEL,
                    contents=prompt + '\n\nResponda APENAS com um JSON válido: {"reply": "...", "actions": [{"type": "...", "label": "...", "payload": {...}}]}.',
                    config=gemini_service.types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.25,
                    ),
                )
                raw_text = (getattr(response, "text", None) or "").strip()
                if raw_text:
                    data_obj = json.loads(raw_text)
                    reply_text = str(data_obj.get("reply") or "").strip()
                    for item in data_obj.get("actions") or []:
                        if not isinstance(item, dict):
                            continue
                        pdict = item.get("payload")
                        if pdict is None and isinstance(item.get("payload_json"), str):
                            try:
                                pdict = json.loads(item["payload_json"])
                            except Exception:
                                pdict = {}
                        pa = ProposedAction(
                            type=item["type"],
                            label=str(item.get("label") or item["type"])[:220],
                            payload=pdict if isinstance(pdict, dict) else {},
                        )
                        actions_json.append(pa.model_dump(mode="json"))
                    if reply_text:
                        source = "gemini"
        except Exception:
            logger.exception("Falha na Assistente IA Gemini; usando motor local.")

    if not reply_text:
        reply_text, actions = _extract_local_actions(payload.message, plan, data, today_dt)
        actions_json = [a.model_dump(mode="json") for a in actions]
        source = "local"

    msg_id = _append_chat_turns(payload.message, reply_text, actions_json, source)
    return {
        "message_id": msg_id,
        "reply": reply_text,
        "actions": actions_json,
        "source": source,
    }


@router.post("/apply-actions")
def apply_assistant_actions(payload: ApplyActionsRequest):
    """Execute user-confirmed AI actions atomically in the ledger (Firestore read-before-write safe)."""
    today_dt = _today()

    def execute(read, write):
        from .cards import Card, Purchase, record_purchase

        # Pre-read all required collections BEFORE any write (Firestore transaction invariant)
        accounts_map = dict(read("accounts", None))
        entries_map = dict(read("entries", None))
        cards_map = dict(read("cards", None))
        invoices_map = dict(read("invoices", None))
        debts_map = dict(read("debts", None))
        plans_map = dict(read("plans", None))
        goals_map = dict(read("goals", None))
        sinking_map = dict(read("sinking_funds", None))
        existing_profile = read("assistant_profile", "main") or AssistantProfile().model_dump()
        chat_doc = read("assistant_messages", "history") if payload.message_id else None

        staged_collections = {
            "accounts": accounts_map,
            "entries": entries_map,
            "cards": cards_map,
            "invoices": invoices_map,
            "debts": debts_map,
            "plans": plans_map,
            "goals": goals_map,
            "sinking_funds": sinking_map,
        }

        def staged_read(kind_name: str, doc_key: str | None):
            col = staged_collections.get(kind_name)
            if col is None:
                return read(kind_name, doc_key)
            if doc_key is None:
                return col
            return col.get(doc_key)

        def staged_write(kind_name: str, doc_key: str, value: Any):
            write(kind_name, doc_key, value)
            col = staged_collections.get(kind_name)
            if col is not None:
                if value is None:
                    col.pop(doc_key, None)
                else:
                    col[doc_key] = value

        def get_active_accounts():
            return [aid for aid, a in accounts_map.items() if not a.get("archived")]

        results = []
        for action in payload.actions:
            active_accounts = get_active_accounts()
            default_acc = active_accounts[0] if active_accounts else None
            p = dict(action.payload or {})
            if action.type == "update_profile":
                merged = {**existing_profile, **{k: v for k, v in p.items() if v is not None}}
                validated = AssistantProfile.model_validate(merged).model_dump(mode="json")
                write("assistant_profile", "main", validated)
                existing_profile = validated
                results.append({"id": action.id, "type": action.type, "status": "ok"})

            elif action.type == "create_account":
                acc_obj = Account.model_validate({
                    "name": p.get("name") or "Conta Principal",
                    "opening": int(p.get("opening") or 0),
                    "type": p.get("type") or "checking",
                    "currency": p.get("currency") or "BRL",
                })
                key = token_hex(10)
                staged_write("accounts", key, acc_obj.model_dump(mode="json"))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "reconcile_account":
                accs_list = [{**a, "id": aid} for aid, a in accounts_map.items()]
                target_acc = _match_account(accs_list, account_id=p.get("account"), text=str(p.get("account_name") or action.label))
                if not target_acc:
                    raise HTTPException(404, "Conta não encontrada para ajustar saldo.")
                aid = target_acc["id"]
                cur_bals = _compute_account_balances(accs_list, list(entries_map.values()))
                cur_bal = cur_bals.get(aid, 0)
                target_bal = int(p.get("target_balance", cur_bal))
                diff = target_bal - cur_bal
                if diff != 0:
                    entry_id = token_hex(10)
                    staged_write("entries", entry_id, {
                        "account": aid,
                        "description": f"Ajuste de saldo · {target_acc['name']}",
                        "category": "Ajuste",
                        "kind": "entrada" if diff > 0 else "variável",
                        "amount": abs(diff),
                        "day": str(p.get("day") or today_dt.isoformat()),
                    })
                results.append({"id": action.id, "type": action.type, "updated_id": aid, "diff": diff, "status": "ok"})

            elif action.type == "create_transfer":
                accs_list = [{**a, "id": aid} for aid, a in accounts_map.items() if not a.get("archived")]
                src = _match_account(accs_list, account_id=p.get("account"), text=str(p.get("source_name") or ""))
                dst = _match_account([a for a in accs_list if not src or a["id"] != src["id"]], account_id=p.get("destination"), text=str(p.get("destination_name") or ""))
                if not src or not dst:
                    raise HTTPException(409, "É necessário ter ao menos duas contas ativas para transferir.")
                t_obj = Transfer.model_validate({
                    "account": src["id"],
                    "destination": dst["id"],
                    "description": p.get("description") or f"Transferência {src['name']} → {dst['name']}",
                    "category": "Transferência",
                    "kind": "transferência",
                    "amount": int(p.get("amount") or 0),
                    "day": p.get("day") or today_dt.isoformat(),
                })
                key = token_hex(10)
                staged_write("entries", key, t_obj.model_dump(mode="json", exclude_none=True))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_card":
                card_obj = Card.model_validate({
                    "name": p.get("name") or "Cartão Principal",
                    "limit": int(p.get("limit") or 100000),
                    "closing": int(p.get("closing") or 25),
                    "due": int(p.get("due") or 2),
                    "account": p.get("account") if p.get("account") in active_accounts else default_acc,
                })
                key = token_hex(10)
                staged_write("cards", key, {**card_obj.model_dump(mode="json"), "used": 0})
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_card_purchase":
                cards_list = [{**c, "id": cid} for cid, c in cards_map.items()]
                target_card = _match_card(cards_list, card_id=p.get("card_id"), text=str(p.get("card_name") or action.label))
                if not target_card:
                    raise HTTPException(404, "Nenhum cartão de crédito encontrado para registrar a compra.")
                cid = target_card["id"]
                p_day = str(p.get("day") or today_dt.isoformat())
                if p_day > today_dt.isoformat():
                    p_day = today_dt.isoformat()
                purchase_obj = Purchase.model_validate({
                    "request_id": "00000000-0000-0000-0000-000000000000",
                    "description": p.get("description") or "Compra no cartão",
                    "category": p.get("category") or "Outros",
                    "kind": "fixo" if p.get("kind") == "fixo" else "variável",
                    "day": p_day,
                    "amount": int(p.get("amount") or 0),
                    "installments": max(1, min(48, int(p.get("installments") or 1))),
                    "scope": p.get("scope") or "pessoal",
                    "tags": p.get("tags") or [],
                })
                key = token_hex(10)
                record_purchase(staged_read, staged_write, cid, purchase_obj, key)
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "pay_invoice":
                unpaid = [{**inv, "id": iid} for iid, inv in invoices_map.items() if not inv.get("paid")]
                inv_target = next((i for i in unpaid if p.get("invoice_id") and i["id"] == p["invoice_id"]), None)
                if not inv_target and p.get("card_id"):
                    inv_target = next((i for i in unpaid if i.get("card") == p["card_id"]), None)
                if not inv_target and unpaid:
                    inv_target = unpaid[0]
                if not inv_target:
                    raise HTTPException(404, "Nenhuma fatura em aberto encontrada.")
                acc_id = p.get("account") if p.get("account") in active_accounts else default_acc
                if not acc_id:
                    raise HTTPException(409, "Cadastre uma conta ativa para debitar o pagamento da fatura.")
                cid = inv_target["card"]
                card_rec = dict(cards_map.get(cid) or {"name": "Cartão", "used": 0})
                pay_day = str(p.get("day") or today_dt.isoformat())
                inv_amt = int(inv_target["amount"])
                entry_id = token_hex(10)
                staged_write("entries", entry_id, {
                    "description": "Pagamento de fatura · " + card_rec["name"],
                    "category": "Fatura",
                    "kind": "variável",
                    "invoice": inv_target["id"],
                    "account": acc_id,
                    "amount": inv_amt,
                    "day": pay_day,
                })
                inv_clean = {k: v for k, v in inv_target.items() if k != "id"}
                staged_write("invoices", inv_target["id"], {**inv_clean, "paid": pay_day, "account": acc_id})
                staged_write("cards", cid, {**card_rec, "used": max(0, int(card_rec.get("used", 0)) - inv_amt)})
                results.append({"id": action.id, "type": action.type, "updated_id": inv_target["id"], "status": "ok"})

            elif action.type == "delete_entry":
                eid = p.get("entry_id")
                if not eid or eid not in entries_map:
                    non_inv = [k for k, v in entries_map.items() if not v.get("invoice")]
                    eid = non_inv[-1] if non_inv else None
                if not eid or eid not in entries_map:
                    raise HTTPException(404, "Lançamento não encontrado para excluir.")
                if entries_map[eid].get("invoice"):
                    raise HTTPException(409, "Estorne pagamentos de fatura diretamente na aba Cartões.")
                staged_write("entries", eid, None)
                for plan_id, series in list(plans_map.items()):
                    changed = False
                    rows_copy = [dict(r) for r in series.get("rows", [])]
                    for row in rows_copy:
                        if row.get("settled") == eid:
                            row.pop("settled", None)
                            row.pop("settled_day", None)
                            row.pop("settled_amount", None)
                            changed = True
                    if changed:
                        staged_write("plans", plan_id, {"rows": rows_copy})
                results.append({"id": action.id, "type": action.type, "deleted_id": eid, "status": "ok"})

            elif action.type == "update_debt":
                debts_list = [{**d, "id": did} for did, d in debts_map.items()]
                target = _match_debt(debts_list, debt_id=p.get("debt_id"), text=str(p.get("debt_name") or action.label))
                if not target:
                    raise HTTPException(404, "Empréstimo não encontrado para atualizar.")
                did = target["id"]
                debt_rec = dict(debts_map[did])
                if p.get("balance") is not None:
                    debt_rec["balance"] = max(0, int(p["balance"]))
                if p.get("min_payment") is not None:
                    debt_rec["min_payment"] = max(1, int(p["min_payment"]))
                if p.get("interest_rate_monthly") is not None:
                    debt_rec["interest_rate_monthly"] = max(0.0, float(p["interest_rate_monthly"]))
                staged_write("debts", did, debt_rec)
                results.append({"id": action.id, "type": action.type, "updated_id": did, "status": "ok"})

            elif action.type == "add_sinking_deposit":
                slist = [{**s, "id": sid} for sid, s in sinking_map.items()]
                target_sf = _match_sinking(slist, fund_id=p.get("sinking_id"), text=str(p.get("name") or action.label))
                if not target_sf:
                    raise HTTPException(404, "Despesa sazonal não encontrada.")
                sid = target_sf["id"]
                sf_rec = dict(sinking_map[sid])
                add_amt = max(0, int(p.get("amount") or 0))
                sf_rec["saved_amount"] = int(sf_rec.get("saved_amount", 0)) + add_amt
                staged_write("sinking_funds", sid, sf_rec)
                results.append({"id": action.id, "type": action.type, "updated_id": sid, "status": "ok"})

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
                    rows = build_plan_installments(plan_obj, plan_obj.months)
                    write("plans", plan_key, {"rows": rows})
                    plans_map[plan_key] = {"rows": rows}
                    debt_data["plan_id"] = plan_key
                write("debts", key, debt_data)
                debts_map[key] = debt_data
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "pay_debt":
                debts_list = [{**d, "id": did} for did, d in debts_map.items()]
                target = _match_debt(debts_list, debt_id=p.get("debt_id"), text=str(p.get("debt_name") or action.label))
                if not target:
                    raise HTTPException(404, "Empréstimo correspondente não encontrado para registrar pagamento.")
                did = target["id"]
                debt_rec = dict(debts_map[did])
                pay_amt = int(p.get("amount") or debt_rec.get("min_payment") or 0)
                if pay_amt <= 0:
                    raise HTTPException(422, "Valor do pagamento de empréstimo deve ser maior que zero.")
                pay_kind = "extra" if p.get("payment_kind") == "extra" else "installment"
                pay_day = str(p.get("day") or today_dt.isoformat())
                debt_rec["balance"] = max(0, int(debt_rec.get("balance", 0)) - pay_amt)
                debt_rec["last_payment_day"] = pay_day
                if pay_kind == "installment":
                    next_paid = int(debt_rec.get("paid_installments", 0)) + 1
                    total_i = debt_rec.get("total_installments")
                    debt_rec["paid_installments"] = min(next_paid, total_i) if total_i else next_paid
                write("debts", did, debt_rec)
                debts_map[did] = debt_rec

                acc_id = p.get("account") if p.get("account") in active_accounts else default_acc
                if p.get("record_entry", True) and acc_id:
                    entry_id = token_hex(10)
                    label_prefix = "Amortização extra" if pay_kind == "extra" else "Parcela"
                    entry_payload = {
                        "description": f"{label_prefix} · {debt_rec['name']}",
                        "category": "Empréstimos",
                        "kind": "fixo" if pay_kind == "installment" else "variável",
                        "amount": pay_amt,
                        "account": acc_id,
                        "day": pay_day,
                        "tags": ["emprestimo", "amortizacao"] if pay_kind == "extra" else ["emprestimo"],
                    }
                    write("entries", entry_id, entry_payload)
                results.append({"id": action.id, "type": action.type, "updated_id": did, "status": "ok"})

            elif action.type == "settle_plan":
                plans_list = [{**pl, "id": pid} for pid, pl in plans_map.items()]
                matched = _match_unsettled_plan_row(
                    plans_list,
                    today_dt,
                    plan_id=p.get("plan_id"),
                    row_index=p.get("row_index"),
                    text=str(p.get("description") or action.label),
                )
                if not matched:
                    raise HTTPException(404, "Agendamento pendente não encontrado para dar baixa.")
                pid, ridx, _ = matched
                series = {"rows": [dict(r) for r in plans_map[pid]["rows"]]}
                row = series["rows"][ridx]
                acc_id = p.get("account") if p.get("account") in active_accounts else (
                    row.get("account") if row.get("account") in active_accounts else default_acc
                )
                if not acc_id:
                    raise HTTPException(409, "Cadastre ao menos uma conta ativa antes de dar baixa em agendamentos.")
                eff_amount = int(p.get("amount") or row.get("amount") or 0)
                if eff_amount <= 0:
                    raise HTTPException(422, "Valor da baixa deve ser maior que zero.")
                pay_day = str(p.get("day") or today_dt.isoformat())
                entry_id = token_hex(10)
                extras = {k: row[k] for k in ("notes", "tags", "scope", "quote_id") if row.get(k)}
                write("entries", entry_id, {
                    "description": row["description"],
                    "category": row["category"],
                    "kind": row["kind"],
                    "amount": eff_amount,
                    "account": acc_id,
                    "day": pay_day,
                    **extras,
                })
                row.update(
                    method="debit",
                    account=acc_id,
                    card=None,
                    settled=entry_id,
                    settled_day=pay_day,
                    settled_amount=eff_amount,
                )
                write("plans", pid, series)
                plans_map[pid] = series
                results.append({"id": action.id, "type": action.type, "updated_id": pid, "entry_id": entry_id, "status": "ok"})

            elif action.type == "contribute_goal":
                goals_list = [{**g, "id": gid} for gid, g in goals_map.items()]
                target_goal = _match_goal(goals_list, goal_id=p.get("goal_id"), text=str(p.get("goal_name") or action.label))
                if not target_goal:
                    raise HTTPException(404, "Meta correspondente não encontrada.")
                gid = target_goal["id"]
                grec = dict(goals_map[gid])
                amt = int(p.get("amount") or 0)
                if amt <= 0:
                    raise HTTPException(422, "Valor do aporte na meta deve ser maior que zero.")
                direction = "withdraw" if p.get("direction") == "withdraw" else "add"
                grec["current"] = max(0, int(grec.get("current", 0)) + (-amt if direction == "withdraw" else amt))
                write("goals", gid, grec)
                goals_map[gid] = grec
                results.append({"id": action.id, "type": action.type, "updated_id": gid, "status": "ok"})

            elif action.type == "save_memory":
                note_in = AssistantNoteInput.model_validate({
                    "text": p.get("text") or action.label,
                    "category": p.get("category") or "lembrete",
                })
                key = token_hex(10)
                write("assistant_notes", key, {
                    "text": note_in.text,
                    "category": note_in.category,
                    "created_at": _now_iso(),
                })
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_plan":
                if not p.get("account") and p.get("method", "debit") == "debit" and default_acc:
                    p["account"] = default_acc
                if not p.get("day"):
                    p["day"] = today_dt.isoformat()
                plan_obj = Plan.model_validate(p)
                key = token_hex(10)
                rows = build_plan_installments(plan_obj, plan_obj.months)
                write("plans", key, {"rows": rows})
                plans_map[key] = {"rows": rows}
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_entry":
                if not p.get("account") or p.get("account") not in active_accounts:
                    if not default_acc:
                        raise HTTPException(409, "Cadastre ao menos uma conta ativa antes de lançar movimentações.")
                    p["account"] = default_acc
                if not p.get("day"):
                    p["day"] = today_dt.isoformat()
                entry_obj = Entry.model_validate(p)
                key = token_hex(10)
                staged_write("entries", key, entry_obj.model_dump(mode="json", exclude_none=True))
                results.append({"id": action.id, "type": action.type, "created_id": key, "status": "ok"})

            elif action.type == "create_goal":
                goal_obj = Goal.model_validate(p)
                key = token_hex(10)
                gdata = goal_obj.model_dump(mode="json")
                write("goals", key, gdata)
                goals_map[key] = gdata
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

        if payload.message_id and chat_doc is not None:
            msgs = [dict(m) for m in (chat_doc.get("messages") or [])]
            changed = False
            for m in msgs:
                if m.get("id") == payload.message_id:
                    m["applied"] = True
                    changed = True
            if changed:
                write("assistant_messages", "history", {"messages": msgs})

        return {"applied": len(results), "results": results}

    return atomic(local_enabled(), execute)
