import calendar
from datetime import date, datetime
from zoneinfo import ZoneInfo
from secrets import token_hex
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..security import require_authenticated_user
from .finance import Settlement, local_enabled, require_account
from .finance_store import atomic

router = APIRouter(prefix="/finance/cards", dependencies=[Depends(require_authenticated_user)])


class Card(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    name: str = Field(min_length=1, max_length=80)
    limit: int = Field(strict=True, gt=0, le=99999999999)
    closing: int = Field(ge=1, le=31)
    due: int = Field(ge=1, le=31)


class Purchase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    request_id: UUID
    description: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=60)
    kind: Literal["fixo", "variável"]
    day: date
    amount: int = Field(strict=True, gt=0, le=99999999999)
    installments: int = Field(ge=1, le=48)


class Payment(Settlement):
    amount: int = Field(strict=True, gt=0)


def cycle_day(day, offset, number):
    year, month = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, month + 1, min(number, calendar.monthrange(year, month + 1)[1]))


@router.post("")
def create_card(card: Card):
    key = token_hex(10)
    def record(read, write):
        if card.account:
            require_account(read, card.account)
        write("cards", key, {**card.model_dump(), "used": 0})
    atomic(local_enabled(), record)
    return {"id": key}


class CardAccount(BaseModel):
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")


@router.put("/{card_id}/account")
def link_account(card_id: str, link: CardAccount):
    def record(read, write):
        card = read("cards", card_id)
        if not card:
            raise HTTPException(404, "Cartão não encontrado.")
        if link.account:
            require_account(read, link.account, (card.get("account"),))
        write("cards", card_id, {**card, "account": link.account})
    atomic(local_enabled(), record)
    return {"id": card_id}


@router.post("/{card_id}/purchases")
def purchase(card_id: str, purchase: Purchase):
    key = purchase.request_id.hex
    atomic(local_enabled(), lambda read, write: record_purchase(read, write, card_id, purchase, key))
    return {"id": key}


def record_purchase(read, write, card_id, purchase, key):
    if purchase.day > datetime.now(ZoneInfo("America/Bahia")).date():
        raise HTTPException(422, "A compra não pode ter data futura.")
    data = purchase.model_dump(mode="json", exclude={"request_id"})
    previous = read("purchases", key)
    if previous:
        if previous["card"] != card_id or any(previous.get(k) != v for k, v in data.items()):
            raise HTTPException(409, "A compra já foi registrada com outros dados.")
        return
    card = read("cards", card_id)
    if not card:
        raise HTTPException(404, "Cartão não encontrado.")
    if card["used"] + purchase.amount > card["limit"]:
        raise HTTPException(409, "A compra excede o limite disponível.")
    part, extra = divmod(purchase.amount, purchase.installments)
    if not part:
        raise HTTPException(422, "Cada parcela precisa ter pelo menos um centavo.")
    offset = int(purchase.day > cycle_day(purchase.day, 0, card["closing"]))
    invoices = []
    for i in range(purchase.installments):
        closing = cycle_day(purchase.day, offset+i, card["closing"])
        due = cycle_day(closing, int(card["due"] <= card["closing"]), card["due"])
        identifier = f"{card_id}-{closing:%Y-%m}"
        invoice = read("invoices", identifier) or {
            "card": card_id, "closing": closing.isoformat(), "due": due.isoformat(), "amount": 0
        }
        if invoice.get("paid"):
            raise HTTPException(409, "Uma das faturas desta compra já foi paga. Confira a data.")
        invoice["amount"] += part + int(i < extra)
        invoices.append((identifier, invoice))
    write("cards", card_id, {**card, "used": card["used"] + purchase.amount})
    write("purchases", key, {**data, "card": card_id,
                             "first_closing": invoices[0][1]["closing"]})
    for identifier, invoice in invoices:
        write("invoices", identifier, invoice)


@router.post("/{card_id}/invoices/{invoice_id}/pay")
def pay(card_id: str, invoice_id: str, payment: Payment):
    if payment.day > datetime.now(ZoneInfo("America/Bahia")).date():
        raise HTTPException(422, "O pagamento não pode ter data futura.")

    def record(read, write):
        invoice = read("invoices", invoice_id)
        if not invoice or invoice["card"] != card_id:
            raise HTTPException(404, "Fatura não encontrada.")
        if invoice.get("paid") or invoice["amount"] != payment.amount:
            raise HTTPException(409, "A fatura foi alterada. Atualize o painel.")
        if payment.day.isoformat() < invoice["closing"]:
            raise HTTPException(422, "O pagamento deve ocorrer a partir do fechamento.")
        require_account(read, payment.account)
        card = read("cards", card_id)
        write("entries", token_hex(10), {"description": "Pagamento de fatura · " + card["name"],
              "category": "Fatura", "kind": "variável", "invoice": invoice_id, **payment.model_dump(mode="json")})
        write("invoices", invoice_id, {**invoice, "paid": payment.day.isoformat(), "account": payment.account})
        write("cards", card_id, {**card, "used": card["used"] - payment.amount})
    atomic(local_enabled(), record)
    return {"id": invoice_id}


class ExpenseEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    source: Literal["entries", "purchases"]
    method: Literal["debit", "credit"]
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    card: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    description: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=60)
    kind: Literal["fixo", "variável"]
    day: date
    amount: int = Field(strict=True, gt=0, le=99999999999)
    installments: int = Field(default=1, ge=1, le=48)


@router.put("/expenses/{identifier}")
def edit_expense(identifier: str, expense: ExpenseEdit):
    """Move an expense and recalculate its invoices in a single transaction."""
    def change(read, write):
        # Stage the changes so Firestore completes all reads before its first write.
        pending = {}

        def staged_read(kind, key):
            if (kind, key) in pending:
                return pending[kind, key]
            return read(kind, key)

        def staged_write(kind, key, value):
            pending[kind, key] = value

        previous = read(expense.source, identifier)
        if not previous:
            raise HTTPException(409, "O lançamento mudou. Atualize o painel e abra novamente.")
        if previous["kind"] not in ("entrada", "fixo", "variável") or previous.get("invoice"):
            raise HTTPException(422, "Escolha um lançamento de despesa.")
        if expense.source == "purchases":
            card_id = previous["card"]
            card = read("cards", card_id)
            first = date.fromisoformat(previous["first_closing"])
            part, extra = divmod(previous["amount"], previous["installments"])
            for offset in range(previous["installments"]):
                closing = cycle_day(first, offset, first.day)
                invoice_id = f"{card_id}-{closing:%Y-%m}"
                invoice = read("invoices", invoice_id)
                if not invoice or invoice.get("paid"):
                    raise HTTPException(409, "Esta compra possui fatura paga e não pode ser alterada por este formulário.")
                invoice["amount"] -= part + int(offset < extra)
                staged_write("invoices", invoice_id, invoice if invoice["amount"] else None)
            staged_write("cards", card_id, {**card, "used": card["used"] - previous["amount"]})
        staged_write(expense.source, identifier, None)

        if expense.method == "credit":
            if not expense.card:
                raise HTTPException(422, "Selecione o cartão.")
            purchase_data = expense.model_dump(include={"description", "category", "kind", "day", "amount", "installments"})
            purchase_data["request_id"] = "00000000-0000-0000-0000-000000000000"
            record_purchase(staged_read, staged_write, expense.card, Purchase(**purchase_data), identifier)
            target_kind = "purchases"
        else:
            if not expense.account:
                raise HTTPException(422, "Selecione a conta corrente.")
            allowed = (previous.get("account"),) if expense.source == "entries" else ()
            require_account(read, expense.account, allowed)
            data = expense.model_dump(mode="json", include={"description", "category", "kind", "day", "amount", "account"})
            staged_write("entries", identifier, data)
            target_kind = "entries"
        if previous.get("reference"):
            pending[target_kind, identifier]["reference"] = previous["reference"]

        # Keep previously settled recurring expenses aligned, including older records.
        for plan_id, plan in read("plans", None).items():
            changed = False
            for row in plan["rows"]:
                if row.get("settled") == identifier:
                    row.update(expense.model_dump(mode="json", include={"description", "category", "kind", "amount"}))
                    row.update(method=expense.method,
                               account=expense.account if expense.method == "debit" else None,
                               card=expense.card if expense.method == "credit" else None)
                    changed = True
            if changed:
                staged_write("plans", plan_id, plan)
        for (kind, key), value in pending.items():
            write(kind, key, value)
    atomic(local_enabled(), change)
    return {"id": identifier}
