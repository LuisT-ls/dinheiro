import calendar
import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo
from secrets import token_hex
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..security import require_authenticated_user
from .finance import Currency, EntrySplit, Settlement, TaxCategory, local_enabled, require_account
from .finance_store import atomic

router = APIRouter(prefix="/finance/cards", dependencies=[Depends(require_authenticated_user)])


def _clean_tags(value: list[str] | None) -> list[str]:
    if not value:
        return []
    seen = set()
    cleaned = []
    for item in value:
        tag = item.strip().lstrip("#")[:30]
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            cleaned.append(tag)
    return cleaned[:10]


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
    notes: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list)
    scope: Literal["pessoal", "profissional"] = "pessoal"
    reference: str | None = Field(default=None, max_length=200)
    merchant: str | None = Field(default=None, max_length=80)
    splits: list[EntrySplit] = Field(default_factory=list, max_length=20)
    reimbursable: int | None = Field(default=None, strict=True, ge=0, le=99999999999)
    reimbursed: bool = False
    reimbursed_by: str | None = Field(default=None, max_length=80)
    tax_deductible: bool = False
    tax_category: TaxCategory | None = None
    provider_doc: str | None = Field(default=None, max_length=32)
    currency: Currency = "BRL"
    original_currency_amount: int | None = Field(default=None, strict=True, gt=0, le=99999999999)
    fx_rate: float | None = Field(default=None, gt=0, le=100000)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)

    @model_validator(mode="after")
    def validate_extras(self):
        if self.splits and sum(s.amount for s in self.splits) != self.amount:
            raise ValueError("A soma da divisão por categorias deve ser igual ao valor total.")
        if self.reimbursable is not None and self.reimbursable > self.amount:
            raise ValueError("O valor reembolsável não pode ser maior que o valor da compra.")
        return self


class Payment(Settlement):
    amount: int = Field(strict=True, gt=0)


def cycle_day(day, offset, number):
    year, month = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, month + 1, min(number, calendar.monthrange(year, month + 1)[1]))


def remove_purchase_staged(read, staged_read, staged_write, identifier, previous=None):
    """Remove an unpaid card purchase from invoices and card used limit (staged)."""
    if previous is None:
        previous = staged_read("purchases", identifier)
    if not previous:
        raise HTTPException(404, "Compra não encontrada.")
    card_id = previous["card"]
    card = staged_read("cards", card_id)
    if not card:
        raise HTTPException(404, "Cartão não encontrado.")
    first = date.fromisoformat(previous["first_closing"])
    part, extra = divmod(previous["amount"], previous["installments"])
    for offset in range(previous["installments"]):
        closing = cycle_day(first, offset, first.day)
        invoice_id = f"{card_id}-{closing:%Y-%m}"
        invoice = staged_read("invoices", invoice_id)
        if not invoice or invoice.get("paid"):
            raise HTTPException(409, "Esta compra possui fatura paga e não pode ser alterada ou excluída.")
        updated_amount = invoice["amount"] - (part + int(offset < extra))
        staged_write("invoices", invoice_id, {**invoice, "amount": updated_amount} if updated_amount > 0 else None)
    staged_write("cards", card_id, {**card, "used": max(0, card["used"] - previous["amount"])})
    staged_write("purchases", identifier, None)
    return previous


def revert_settled_plans_staged(read, staged_write, entry_id):
    for plan_id, plan in read("plans", None).items():
        changed = False
        for row in plan["rows"]:
            if row.get("settled") == entry_id:
                row.pop("settled", None)
                row.pop("settled_day", None)
                row.pop("settled_amount", None)
                changed = True
        if changed:
            staged_write("plans", plan_id, plan)


@router.post("")
def create_card(card: Card):
    key = token_hex(10)

    def record(read, write):
        if card.account:
            require_account(read, card.account)
        write("cards", key, {**card.model_dump(), "used": 0})

    atomic(local_enabled(), record)
    return {"id": key}


@router.put("/{card_id}")
def update_card(card_id: str, card: Card):
    def record(read, write):
        existing = read("cards", card_id)
        if not existing:
            raise HTTPException(404, "Cartão não encontrado.")
        if card.limit < existing.get("used", 0):
            raise HTTPException(409, "O limite não pode ser menor que o valor atualmente utilizado.")
        if card.account:
            require_account(read, card.account, (existing.get("account"),))
        write("cards", card_id, {**existing, **card.model_dump()})

    atomic(local_enabled(), record)
    return {"id": card_id}


@router.delete("/{card_id}")
def delete_card(card_id: str):
    def remove(read, write):
        existing = read("cards", card_id)
        if not existing:
            raise HTTPException(404, "Cartão não encontrado.")
        all_purchases = read("purchases", None)
        all_invoices = read("invoices", None)
        all_entries = read("entries", None)
        all_plans = read("plans", None)

        card_purchases = [pid for pid, p in all_purchases.items() if p.get("card") == card_id]
        card_invoices = {iid for iid, inv in all_invoices.items() if inv.get("card") == card_id}

        # Unlink invoice reference from paid bank entries so historical bank balances remain intact.
        for eid, entry in all_entries.items():
            if entry.get("invoice") in card_invoices:
                updated = {k: v for k, v in entry.items() if k != "invoice"}
                write("entries", eid, updated)

        # Clear card reference on pending/settled plans pointing to this card.
        for plan_id, plan in all_plans.items():
            changed = False
            for row in plan["rows"]:
                if row.get("card") == card_id:
                    row["card"] = None
                    if not row.get("settled"):
                        row["method"] = "debit"
                    changed = True
                if row.get("settled") in card_purchases:
                    row.pop("settled", None)
                    row.pop("settled_day", None)
                    row.pop("settled_amount", None)
                    changed = True
            if changed:
                write("plans", plan_id, plan)

        for pid in card_purchases:
            write("purchases", pid, None)
        for iid in card_invoices:
            write("invoices", iid, None)
        write("cards", card_id, None)

    atomic(local_enabled(), remove)
    return {"id": card_id}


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


@router.delete("/purchases/{identifier}")
def delete_purchase(identifier: str):
    def remove(read, write):
        pending = {}

        def staged_read(kind, key):
            if (kind, key) in pending:
                return pending[kind, key]
            return read(kind, key)

        def staged_write(kind, key, value):
            pending[kind, key] = value

        remove_purchase_staged(read, staged_read, staged_write, identifier)
        revert_settled_plans_staged(read, staged_write, identifier)
        for (kind, key), value in pending.items():
            write(kind, key, value)

    atomic(local_enabled(), remove)
    return {"id": identifier}


class ImportedCardPurchase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    description: str = Field(min_length=1, max_length=160)
    category: str = Field(default="Sem categoria", min_length=1, max_length=60)
    kind: Literal["fixo", "variável"] = "variável"
    day: date
    amount: int = Field(strict=True, gt=0, le=99999999999)
    installments: int = Field(default=1, ge=1, le=48)
    reference: str = Field(min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list)
    scope: Literal["pessoal", "profissional"] = "pessoal"
    merchant: str | None = Field(default=None, max_length=80)
    splits: list[EntrySplit] = Field(default_factory=list, max_length=20)
    reimbursable: int | None = Field(default=None, strict=True, ge=0, le=99999999999)
    reimbursed: bool = False
    reimbursed_by: str | None = Field(default=None, max_length=80)
    tax_deductible: bool = False
    tax_category: TaxCategory | None = None
    provider_doc: str | None = Field(default=None, max_length=32)
    currency: Currency = "BRL"
    original_currency_amount: int | None = Field(default=None, strict=True, gt=0, le=99999999999)
    fx_rate: float | None = Field(default=None, gt=0, le=100000)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)

    @model_validator(mode="after")
    def validate_extras(self):
        if self.splits and sum(s.amount for s in self.splits) != self.amount:
            raise ValueError("A soma da divisão por categorias deve ser igual ao valor total.")
        if self.reimbursable is not None and self.reimbursable > self.amount:
            raise ValueError("O valor reembolsável não pode ser maior que o lançamento.")
        return self


@router.post("/{card_id}/imports")
def import_card_purchases(card_id: str, rows: list[ImportedCardPurchase]):
    if not 1 <= len(rows) <= 400:
        raise HTTPException(422, "Selecione de 1 a 400 linhas por importação.")

    def commit(read, write):
        pending = {}

        def staged_read(kind, key):
            if (kind, key) in pending:
                return pending[kind, key]
            return read(kind, key)

        def staged_write(kind, key, value):
            pending[kind, key] = value

        if staged_read("cards", card_id) is None:
            raise HTTPException(404, "Cartão não encontrado.")

        count = 0
        seen = set()
        for row in rows:
            key = hashlib.sha256(f"card-import/{card_id}/{row.reference}".encode()).hexdigest()
            if key in seen or staged_read("purchases", key) is not None or staged_read("entries", key) is not None:
                continue
            seen.add(key)
            p = Purchase(
                request_id="00000000-0000-0000-0000-000000000000",
                description=row.description,
                category=row.category,
                kind=row.kind,
                day=row.day,
                amount=row.amount,
                installments=row.installments,
                notes=row.notes,
                tags=row.tags,
                scope=row.scope,
                reference=row.reference,
            )
            record_purchase(staged_read, staged_write, card_id, p, key)
            count += 1

        for (kind, key), value in pending.items():
            write(kind, key, value)
        return {"count": count}

    return atomic(local_enabled(), commit)


def record_purchase(read, write, card_id, purchase, key):
    if purchase.day > datetime.now(ZoneInfo("America/Bahia")).date():
        raise HTTPException(422, "A compra não pode ter data futura.")
    data = purchase.model_dump(mode="json", exclude={"request_id"}, exclude_none=True)
    if not data.get("tags"):
        data.pop("tags", None)
    if not data.get("splits"):
        data.pop("splits", None)
    if data.get("scope") == "pessoal":
        data.pop("scope", None)
    if data.get("currency") == "BRL":
        data.pop("currency", None)
    if not data.get("reimbursed"):
        data.pop("reimbursed", None)
    if not data.get("tax_deductible"):
        data.pop("tax_deductible", None)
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
        closing = cycle_day(purchase.day, offset + i, card["closing"])
        due = cycle_day(closing, int(card["due"] <= card["closing"]), card["due"])
        identifier = f"{card_id}-{closing:%Y-%m}"
        invoice = read("invoices", identifier) or {
            "card": card_id, "closing": closing.isoformat(), "due": due.isoformat(), "amount": 0
        }
        if invoice.get("paid"):
            raise HTTPException(409, "Uma das faturas desta compra já foi paga. Confira a data.")
        invoice = {**invoice, "amount": invoice["amount"] + part + int(i < extra)}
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
        write("cards", card_id, {**card, "used": max(0, card["used"] - payment.amount)})

    atomic(local_enabled(), record)
    return {"id": invoice_id}


@router.post("/{card_id}/invoices/{invoice_id}/unpay")
def unpay(card_id: str, invoice_id: str):
    def record(read, write):
        invoice = read("invoices", invoice_id)
        if not invoice or invoice["card"] != card_id:
            raise HTTPException(404, "Fatura não encontrada.")
        if not invoice.get("paid"):
            raise HTTPException(409, "Esta fatura não está marcada como paga.")
        card = read("cards", card_id)
        if not card:
            raise HTTPException(404, "Cartão não encontrado.")
        entries = read("entries", None)
        payment_entries = [eid for eid, e in entries.items() if e.get("invoice") == invoice_id]

        for eid in payment_entries:
            write("entries", eid, None)
        reopened = {k: v for k, v in invoice.items() if k not in ("paid", "account")}
        write("invoices", invoice_id, reopened)
        write("cards", card_id, {**card, "used": card["used"] + invoice["amount"]})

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
    notes: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list)
    scope: Literal["pessoal", "profissional"] = "pessoal"
    merchant: str | None = Field(default=None, max_length=80)
    splits: list[EntrySplit] = Field(default_factory=list, max_length=20)
    reimbursable: int | None = Field(default=None, strict=True, ge=0, le=99999999999)
    reimbursed: bool = False
    reimbursed_by: str | None = Field(default=None, max_length=80)
    tax_deductible: bool = False
    tax_category: TaxCategory | None = None
    provider_doc: str | None = Field(default=None, max_length=32)
    currency: Currency = "BRL"
    original_currency_amount: int | None = Field(default=None, strict=True, gt=0, le=99999999999)
    fx_rate: float | None = Field(default=None, gt=0, le=100000)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)

    @model_validator(mode="after")
    def validate_extras(self):
        if self.splits and sum(s.amount for s in self.splits) != self.amount:
            raise ValueError("A soma da divisão por categorias deve ser igual ao valor total.")
        if self.reimbursable is not None and self.reimbursable > self.amount:
            raise ValueError("O valor reembolsável não pode ser maior que o lançamento.")
        return self


@router.put("/expenses/{identifier}")
def edit_expense(identifier: str, expense: ExpenseEdit):
    """Move an expense and recalculate its invoices in a single transaction."""
    def change(read, write):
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
            remove_purchase_staged(read, staged_read, staged_write, identifier, previous)
        else:
            staged_write(expense.source, identifier, None)

        if expense.method == "credit":
            if not expense.card:
                raise HTTPException(422, "Selecione o cartão.")
            purchase_data = expense.model_dump(
                include={
                    "description", "category", "kind", "day", "amount", "installments",
                    "notes", "tags", "scope", "merchant", "splits",
                    "reimbursable", "reimbursed", "reimbursed_by",
                    "tax_deductible", "tax_category", "provider_doc",
                    "currency", "original_currency_amount", "fx_rate",
                }
            )
            purchase_data["request_id"] = "00000000-0000-0000-0000-000000000000"
            record_purchase(staged_read, staged_write, expense.card, Purchase(**purchase_data), identifier)
            target_kind = "purchases"
        else:
            if not expense.account:
                raise HTTPException(422, "Selecione a conta corrente.")
            allowed = (previous.get("account"),) if expense.source == "entries" else ()
            require_account(read, expense.account, allowed)
            data = expense.model_dump(
                mode="json",
                include={
                    "description", "category", "kind", "day", "amount", "account",
                    "notes", "tags", "scope", "merchant", "splits",
                    "reimbursable", "reimbursed", "reimbursed_by",
                    "tax_deductible", "tax_category", "provider_doc",
                    "currency", "original_currency_amount", "fx_rate",
                },
                exclude_none=True,
            )
            if not data.get("tags"):
                data.pop("tags", None)
            if not data.get("splits"):
                data.pop("splits", None)
            if data.get("scope") == "pessoal":
                data.pop("scope", None)
            if data.get("currency") == "BRL":
                data.pop("currency", None)
            if not data.get("reimbursed"):
                data.pop("reimbursed", None)
            if not data.get("tax_deductible"):
                data.pop("tax_deductible", None)
            staged_write("entries", identifier, data)
            target_kind = "entries"
        if previous.get("reference"):
            pending[target_kind, identifier]["reference"] = previous["reference"]
        if previous.get("quote_id"):
            pending[target_kind, identifier]["quote_id"] = previous["quote_id"]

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
