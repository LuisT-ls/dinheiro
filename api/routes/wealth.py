"""Wealth management, AI Financial Copilot, Receipt OCR, FX rates, and Open Finance Brasil."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import time
from datetime import date, datetime
from secrets import token_hex
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..rate_limit import enforce_rate_limit
from ..security import require_authenticated_user
from .finance import Currency, ledger, local_enabled, require_account
from .finance_store import atomic

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance", dependencies=[Depends(require_authenticated_user)])

AssetClass = Literal["renda_fixa", "tesouro", "acoes", "fiis", "etfs", "cripto", "previdencia", "outros"]

# ---- FX Rates (BRL / USD / EUR) ----

_FX_CACHE: dict[str, object] = {"expires": 0.0, "data": None}
_FX_FALLBACK = {"BRL": 1.0, "USD": 5.80, "EUR": 6.25}


@router.get("/fx")
def get_fx_rates():
    """Return BRL exchange rates for USD and EUR (cached 1h, safe fallback)."""
    now = time.time()
    if _FX_CACHE["data"] and now < float(_FX_CACHE["expires"]):
        return _FX_CACHE["data"]

    rates = dict(_FX_FALLBACK)
    source = "fallback"
    try:
        resp = httpx.get("https://economia.awesomeapi.com.br/last/USD-BRL,EUR-BRL", timeout=3.5)
        if resp.status_code == 200:
            payload = resp.json()
            usd = float(payload.get("USDBRL", {}).get("bid") or 0)
            eur = float(payload.get("EURBRL", {}).get("bid") or 0)
            if usd > 0:
                rates["USD"] = round(usd, 4)
            if eur > 0:
                rates["EUR"] = round(eur, 4)
            source = "awesomeapi"
    except Exception:
        logger.debug("Usando cotações de fallback para USD/EUR.")

    result = {
        "base": "BRL",
        "rates": rates,
        "source": source,
        "updated_at": datetime.now(ZoneInfo("America/Bahia")).isoformat(),
    }
    _FX_CACHE["data"] = result
    _FX_CACHE["expires"] = now + 3600
    return result


# ---- Investments ----

class Investment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    ticker: str | None = Field(default=None, max_length=20)
    asset_class: AssetClass = "renda_fixa"
    institution: str | None = Field(default=None, max_length=80)
    quantity: float = Field(gt=0, le=1_000_000_000)
    avg_price: int = Field(strict=True, gt=0, le=99999999999)
    current_price: int = Field(strict=True, gt=0, le=99999999999)
    currency: Currency = "BRL"
    annual_yield_pct: float | None = Field(default=None, ge=0, le=500)
    notes: str | None = Field(default=None, max_length=400)


class DividendRecord(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    day: date
    amount: int = Field(strict=True, gt=0, le=99999999999)
    kind: Literal["dividendo", "jcp", "rendimento", "aluguel"] = "rendimento"
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    record_entry: bool = False


@router.post("/investments", status_code=201)
def create_investment(inv: Investment):
    key = token_hex(10)

    def save_inv(read, write):
        data = {**inv.model_dump(mode="json", exclude_none=True), "dividends": []}
        write("investments", key, data)
        return {**data, "id": key}

    return atomic(local_enabled(), save_inv)


@router.put("/investments/{identifier}")
def update_investment(identifier: str, inv: Investment):
    def save_inv(read, write):
        existing = read("investments", identifier)
        if existing is None:
            raise HTTPException(404, "Investimento não encontrado.")
        data = {
            **inv.model_dump(mode="json", exclude_none=True),
            "dividends": existing.get("dividends", []),
        }
        write("investments", identifier, data)
        return {**data, "id": identifier}

    return atomic(local_enabled(), save_inv)


@router.delete("/investments/{identifier}")
def delete_investment(identifier: str):
    def remove(read, write):
        if read("investments", identifier) is None:
            raise HTTPException(404, "Investimento não encontrado.")
        write("investments", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


@router.post("/investments/{identifier}/dividend")
def record_dividend(identifier: str, div: DividendRecord):
    def apply(read, write):
        existing = read("investments", identifier)
        if existing is None:
            raise HTTPException(404, "Investimento não encontrado.")
        if div.record_entry and div.account:
            require_account(read, div.account)
        div_item = {
            "id": token_hex(6),
            "day": div.day.isoformat(),
            "amount": div.amount,
            "kind": div.kind,
        }
        dividends = [*(existing.get("dividends") or []), div_item]
        updated = {**existing, "dividends": dividends}
        write("investments", identifier, updated)
        if div.record_entry and div.account:
            write("entries", token_hex(10), {
                "account": div.account,
                "category": "Investimentos",
                "day": div.day.isoformat(),
                "description": f"Provento ({div.kind.upper()}) · {existing['name']}",
                "kind": "entrada",
                "amount": div.amount,
                "tags": ["proventos"],
            })
        return {**updated, "id": identifier}

    return atomic(local_enabled(), apply)


# ---- Debts & Loans (Empréstimos, Financiamentos, Snowball / Avalanche) ----

LoanType = Literal["pessoal", "consignado", "financiamento", "cartao", "familiar", "outro"]


class Debt(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    loan_type: LoanType = "pessoal"
    balance: int = Field(strict=True, ge=0, le=99999999999)
    original_amount: int | None = Field(default=None, strict=True, gt=0, le=99999999999)
    interest_rate_monthly: float = Field(ge=0, le=100)
    min_payment: int = Field(strict=True, gt=0, le=99999999999)
    total_installments: int | None = Field(default=None, ge=1, le=480)
    paid_installments: int = Field(default=0, ge=0, le=480)
    due_day: int | None = Field(default=None, ge=1, le=31)
    creditor: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=400)
    schedule_in_agenda: bool = False
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")


class DebtPayment(BaseModel):
    amount: int = Field(strict=True, gt=0, le=99999999999)
    day: date
    payment_kind: Literal["installment", "extra"] = "installment"
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    record_entry: bool = False


@router.post("/debts", status_code=201)
def create_debt(debt: Debt):
    key = token_hex(10)

    def save_debt(read, write):
        from .finance import Plan, installments as build_installments

        data = debt.model_dump(mode="json", exclude={"schedule_in_agenda", "account"}, exclude_none=True)
        if not data.get("original_amount"):
            data["original_amount"] = max(debt.balance, debt.min_payment)
        if debt.schedule_in_agenda and debt.balance > 0:
            if debt.account:
                require_account(read, debt.account)
            today_dt = datetime.now(ZoneInfo("America/Bahia")).date()
            due_d = min(debt.due_day or today_dt.day, 28)
            first_day = date(today_dt.year, today_dt.month, due_d)
            if first_day < today_dt:
                ny, nm = divmod(today_dt.year * 12 + today_dt.month, 12)
                first_day = date(ny, nm + 1, due_d)
            remaining_months = (
                max(1, debt.total_installments - debt.paid_installments)
                if debt.total_installments
                else min(60, max(1, (debt.balance + debt.min_payment - 1) // debt.min_payment))
            )
            plan_key = token_hex(10)
            plan = Plan(
                description=f"Parcela · {debt.name}",
                category="Empréstimos",
                kind="fixo",
                day=first_day,
                amount=debt.min_payment,
                months=min(120, remaining_months),
                method="debit",
                account=debt.account,
                tags=["emprestimo"],
            )
            write("plans", plan_key, {"rows": build_installments(plan, plan.months)})
            data["plan_id"] = plan_key
        write("debts", key, data)
        return {**data, "id": key}

    return atomic(local_enabled(), save_debt)


@router.put("/debts/{identifier}")
def update_debt(identifier: str, debt: Debt):
    def save_debt(read, write):
        existing = read("debts", identifier)
        if existing is None:
            raise HTTPException(404, "Empréstimo não encontrado.")
        data = debt.model_dump(mode="json", exclude={"schedule_in_agenda", "account"}, exclude_none=True)
        if existing.get("plan_id"):
            data["plan_id"] = existing["plan_id"]
        write("debts", identifier, data)
        return {**data, "id": identifier}

    return atomic(local_enabled(), save_debt)


@router.delete("/debts/{identifier}")
def delete_debt(identifier: str):
    def remove(read, write):
        if read("debts", identifier) is None:
            raise HTTPException(404, "Empréstimo não encontrado.")
        write("debts", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


@router.post("/debts/{identifier}/pay")
def pay_debt(identifier: str, payment: DebtPayment):
    def apply(read, write):
        existing = read("debts", identifier)
        if existing is None:
            raise HTTPException(404, "Empréstimo não encontrado.")
        if payment.record_entry and payment.account:
            require_account(read, payment.account)
        next_balance = max(0, int(existing.get("balance", 0)) - payment.amount)
        next_paid = int(existing.get("paid_installments", 0))
        if payment.payment_kind == "installment":
            next_paid += 1
            if existing.get("total_installments"):
                next_paid = min(next_paid, int(existing["total_installments"]))
        updated = {**existing, "balance": next_balance, "paid_installments": next_paid}
        write("debts", identifier, updated)
        if payment.record_entry and payment.account:
            prefix = "Amortização extra · " if payment.payment_kind == "extra" else "Parcela empréstimo · "
            write("entries", token_hex(10), {
                "account": payment.account,
                "category": "Empréstimos",
                "day": payment.day.isoformat(),
                "description": f"{prefix}{existing['name']}",
                "kind": "fixo" if payment.payment_kind == "installment" else "variável",
                "amount": payment.amount,
                "tags": ["emprestimo", "amortizacao"] if payment.payment_kind == "extra" else ["emprestimo"],
            })
        return {**updated, "id": identifier}

    return atomic(local_enabled(), apply)


# ---- Sinking Funds / True Expenses (IPVA, IPTU, Seguro, Natal) ----

class SinkingFund(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    target_amount: int = Field(strict=True, gt=0, le=99999999999)
    saved_amount: int = Field(default=0, strict=True, ge=0, le=99999999999)
    due_date: date
    recurrence: Literal["annual", "semiannual", "once"] = "annual"
    category: str = Field(default="Sazonais", min_length=1, max_length=60)
    notes: str | None = Field(default=None, max_length=300)


class SinkingContribution(BaseModel):
    amount: int = Field(strict=True, ge=-99999999999, le=99999999999)


@router.post("/sinking-funds", status_code=201)
def create_sinking_fund(fund: SinkingFund):
    key = token_hex(10)

    def save_fund(read, write):
        data = fund.model_dump(mode="json", exclude_none=True)
        write("sinking_funds", key, data)
        return {**data, "id": key}

    return atomic(local_enabled(), save_fund)


@router.put("/sinking-funds/{identifier}")
def update_sinking_fund(identifier: str, fund: SinkingFund):
    def save_fund(read, write):
        if read("sinking_funds", identifier) is None:
            raise HTTPException(404, "Despesa sazonal não encontrada.")
        data = fund.model_dump(mode="json", exclude_none=True)
        write("sinking_funds", identifier, data)
        return {**data, "id": identifier}

    return atomic(local_enabled(), save_fund)


@router.delete("/sinking-funds/{identifier}")
def delete_sinking_fund(identifier: str):
    def remove(read, write):
        if read("sinking_funds", identifier) is None:
            raise HTTPException(404, "Despesa sazonal não encontrada.")
        write("sinking_funds", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


@router.post("/sinking-funds/{identifier}/contribute")
def contribute_sinking_fund(identifier: str, contrib: SinkingContribution):
    if contrib.amount == 0:
        raise HTTPException(422, "Informe um valor diferente de zero.")

    def apply(read, write):
        existing = read("sinking_funds", identifier)
        if existing is None:
            raise HTTPException(404, "Despesa sazonal não encontrada.")
        next_saved = int(existing.get("saved_amount", 0)) + contrib.amount
        if next_saved < 0:
            raise HTTPException(422, "O valor reservado não pode ficar negativo.")
        updated = {**existing, "saved_amount": next_saved}
        write("sinking_funds", identifier, updated)
        return {**updated, "id": identifier}

    return atomic(local_enabled(), apply)


# ---- AI Financial Copilot Chat & Multimodal Receipt OCR ----

class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=2000)


class FinanceChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=2, max_length=1000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=10)


@router.post("/ai/chat")
def finance_ai_chat(request: Request, payload: FinanceChatRequest):
    enforce_rate_limit(request, "finance-ai-chat", limit=20, window_seconds=60)
    from ..services.gemini_service import responder_copiloto_financeiro

    data = ledger()
    today = datetime.now(ZoneInfo("America/Bahia")).date().isoformat()
    return responder_copiloto_financeiro(
        payload.question,
        ledger_data=data,
        today=today,
        history=[t.model_dump() for t in payload.history],
    )


class ReceiptOCRRequest(BaseModel):
    mime_type: Literal["image/jpeg", "image/png", "image/webp", "application/pdf"]
    data_base64: str = Field(min_length=16, max_length=6_000_000)
    filename: str | None = Field(default=None, max_length=120)


@router.post("/ai/parse-receipt")
def parse_receipt_ocr(request: Request, payload: ReceiptOCRRequest):
    enforce_rate_limit(request, "finance-ai-ocr", limit=15, window_seconds=60)
    from ..services.gemini_service import interpretar_comprovante_multimodal

    try:
        raw_bytes = base64.b64decode(payload.data_base64, validate=True)
    except Exception as error:
        raise HTTPException(422, "Arquivo base64 inválido.") from error
    if len(raw_bytes) > 4_000_000:
        raise HTTPException(422, "Envie uma imagem ou PDF de até 4 MB.")

    data = ledger()
    active_accounts = [a for a in data.get("accounts", []) if not a.get("archived")]
    cards_list = data.get("cards", [])
    categories = sorted({
        "Alimentação", "Moradia", "Transporte", "Saúde", "Lazer", "Assinaturas",
        "Educação", "Compras", "Salário", "Serviços", "Investimentos",
        *(b.get("category", "") for b in data.get("budgets", []) if b.get("category")),
    })
    today = datetime.now(ZoneInfo("America/Bahia")).date().isoformat()
    try:
        return interpretar_comprovante_multimodal(
            raw_bytes=raw_bytes,
            mime_type=payload.mime_type,
            accounts=active_accounts,
            cards=cards_list,
            categories=categories,
            today=today,
        )
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from error


# ---- Open Finance Brasil (Pluggy) ----

def _pluggy_credentials() -> tuple[str | None, str | None]:
    return os.getenv("PLUGGY_CLIENT_ID"), os.getenv("PLUGGY_CLIENT_SECRET")


def _pluggy_api_key() -> str:
    client_id, client_secret = _pluggy_credentials()
    if not client_id or not client_secret:
        raise HTTPException(503, "Open Finance (Pluggy) não está configurado. Defina PLUGGY_CLIENT_ID e PLUGGY_CLIENT_SECRET.")
    resp = httpx.post(
        "https://api.pluggy.ai/auth",
        json={"clientId": client_id, "clientSecret": client_secret},
        timeout=10,
    )
    if resp.status_code != 200:
        raise HTTPException(502, "Falha na autenticação com a API Pluggy.")
    api_key = resp.json().get("apiKey")
    if not api_key:
        raise HTTPException(502, "API Pluggy não retornou chave de sessão.")
    return api_key


@router.get("/open-finance/status")
def open_finance_status():
    client_id, client_secret = _pluggy_credentials()
    configured = bool(client_id and client_secret)
    return {
        "provider": "pluggy",
        "configured": configured,
        "docs_url": "https://docs.pluggy.ai",
        "env_vars": ["PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET"],
    }


@router.post("/open-finance/connect-token")
def open_finance_connect_token():
    api_key = _pluggy_api_key()
    resp = httpx.post(
        "https://api.pluggy.ai/connect_token",
        headers={"X-API-KEY": api_key},
        json={},
        timeout=10,
    )
    if resp.status_code >= 400:
        raise HTTPException(502, "Não foi possível gerar o token de conexão Open Finance.")
    return {"accessToken": resp.json().get("accessToken")}


class PluggySyncRequest(BaseModel):
    item_id: str = Field(min_length=4, max_length=120)
    account_id: str = Field(pattern=r"^[A-Za-z0-9]{20}$")


@router.post("/open-finance/sync")
def open_finance_sync(payload: PluggySyncRequest):
    """Fetch transactions from a connected Pluggy item and deduplicate into a local account."""
    api_key = _pluggy_api_key()
    headers = {"X-API-KEY": api_key}
    acc_resp = httpx.get(
        "https://api.pluggy.ai/accounts",
        headers=headers,
        params={"itemId": payload.item_id},
        timeout=15,
    )
    if acc_resp.status_code >= 400:
        raise HTTPException(502, "Não foi possível consultar contas no Open Finance.")
    pluggy_accounts = acc_resp.json().get("results", [])
    fetched_rows = []
    for p_acc in pluggy_accounts[:5]:
        tx_resp = httpx.get(
            "https://api.pluggy.ai/transactions",
            headers=headers,
            params={"accountId": p_acc["id"], "pageSize": 200},
            timeout=15,
        )
        if tx_resp.status_code != 200:
            continue
        for tx in tx_resp.json().get("results", []):
            raw_amount = float(tx.get("amount") or 0)
            cents = abs(round(raw_amount * 100))
            if cents <= 0:
                continue
            tx_day = str(tx.get("date") or "")[:10]
            if len(tx_day) != 10:
                continue
            fetched_rows.append({
                "account": payload.account_id,
                "day": tx_day,
                "description": str(tx.get("description") or "Movimento Open Finance")[:160],
                "amount": cents,
                "kind": "entrada" if raw_amount > 0 else "variável",
                "category": "Sem categoria",
                "reference": f"pluggy:{tx.get('id') or token_hex(8)}",
            })

    def commit(read, write):
        require_account(read, payload.account_id)
        imported = 0
        for row in fetched_rows:
            key = hashlib.sha256(f"import/{row['account']}/{row['reference']}".encode()).hexdigest()
            if read("entries", key) is None and read("purchases", key) is None:
                write("entries", key, row)
                imported += 1
        return {"imported": imported, "scanned": len(fetched_rows)}

    return atomic(local_enabled(), commit)

