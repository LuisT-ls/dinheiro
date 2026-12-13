import os
import calendar
import hashlib
from secrets import token_hex
from uuid import UUID
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Literal

from google.cloud import firestore
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .finance_store import atomic
from . import local_finance
from ..config import db
from ..security import require_authenticated_user

router = APIRouter(prefix="/finance", dependencies=[Depends(require_authenticated_user)])


class Account(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    archived: bool = False
    opening: int = Field(strict=True, ge=-99999999999, le=99999999999)


class Entry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    account: str = Field(pattern=r"^[A-Za-z0-9]{20}$")
    category: str = Field(default="Sem categoria", min_length=1, max_length=60)
    day: date
    description: str = Field(min_length=1, max_length=160)
    kind: Literal["entrada", "fixo", "variável"]
    amount: int = Field(strict=True, gt=0, le=99999999999)


class Transfer(Entry):
    kind: Literal["transferência"]
    destination: str = Field(pattern=r"^[A-Za-z0-9]{20}$")


def local_enabled():
    return (db is None and os.getenv("FINANCE_LOCAL_STORAGE") == "1"
            and not os.getenv("VERCEL")
            and os.getenv("ENVIRONMENT", "").lower() not in {"production", "prod"})


def collection(name):
    if db is None:
        raise HTTPException(503, "Firestore indisponível.")
    return db.collection(f"finance_{name}")


def save(name, model):
    document = collection(name).document()
    data = model.model_dump(mode="json")
    document.create(data)
    return {**data, "id": document.id}


@router.get("")
def ledger():
    if local_enabled():
        return {**local_finance.read(), "storage": "local"}
    return {
        name: [{**doc.to_dict(), "id": doc.id} for doc in collection(name).stream()]
        for name in ("accounts", "entries", "plans", "budgets", "cards", "purchases", "invoices")
    }


@router.post("/accounts", status_code=201)
def create_account(account: Account):
    if local_enabled():
        return local_finance.insert("accounts", account.model_dump(mode="json"))
    return save("accounts", account)


@router.post("/entries", status_code=201)
def create_entry(entry: Entry):
    return store_entry(entry)


@router.post("/transfers", status_code=201)
def create_transfer(entry: Transfer):
    if entry.account == entry.destination:
        raise HTTPException(422, "Escolha duas contas diferentes.")
    return store_entry(entry)


def store_entry(entry: Entry):
    return persist_entry(entry)


def require_account(read, key, allowed=()):
    account = read("accounts", key)
    if account is None or (account.get("archived") and key not in allowed):
        raise HTTPException(409, "Selecione uma conta ativa.")


def persist_entry(entry, identifier=None):
    key = identifier or token_hex(10)
    payload = entry.model_dump(mode="json")

    def change(read, write):
        previous = read("entries", key) if identifier else {}
        if previous is None:
            raise HTTPException(404, "Lançamento não encontrado.")
        if previous.get("invoice"):
            raise HTTPException(409, "Pagamento vinculado a uma fatura.")
        if identifier and (previous["kind"] == "transferência") != isinstance(entry, Transfer):
            raise HTTPException(422, "Tipo de lançamento incompatível.")
        allowed = (previous.get("account"), previous.get("destination"))
        require_account(read, entry.account, allowed)
        if isinstance(entry, Transfer):
            if entry.destination == entry.account:
                raise HTTPException(422, "Escolha contas diferentes.")
            require_account(read, entry.destination, allowed)
        write("entries", key, {**previous, **payload})
        return {**payload, "id": key}
    return atomic(local_enabled(), change)


@router.put("/entries/{identifier}")
def update_entry(identifier: str, entry: Transfer | Entry):
    return persist_entry(entry, identifier)


def manage_account(identifier, action, account=None):
    payload = account.model_dump(mode="json") if account else None
    if local_enabled():
        if not local_finance.manage_account(identifier, action, payload):
            raise HTTPException(404, "Conta não encontrada.")
    else:
        reference = collection("accounts").document(identifier)

        @firestore.transactional
        def update(transaction):
            if not reference.get(transaction=transaction).exists:
                raise HTTPException(404, "Conta não encontrada.")
            if action == "edit":
                transaction.update(reference, payload)
                return
            related = {}
            for field in ("account", "destination"):
                query = collection("entries").where(field, "==", identifier)
                for doc in query.stream(transaction=transaction):
                    related[doc.id] = doc.reference
            linked_cards = []
            if action == "delete":
                linked_cards = list(collection("cards").where("account", "==", identifier).stream(transaction=transaction))
            for entry in related.values():
                transaction.delete(entry)
            if action == "delete":
                for card in linked_cards:
                    transaction.update(card.reference, {"account": None})
                transaction.delete(reference)

        update(db.transaction())
    return {"id": identifier}


@router.put("/accounts/{identifier}")
def edit_account(identifier: str, account: Account):
    return manage_account(identifier, "edit", account)


@router.delete("/accounts/{identifier}/entries")
def clear_account(identifier: str):
    return manage_account(identifier, "clear")


@router.delete("/accounts/{identifier}")
def delete_account(identifier: str):
    return manage_account(identifier, "delete")


class Plan(BaseModel):
    estimated: bool = False
    model_config = ConfigDict(str_strip_whitespace=True)
    description: str = Field(min_length=1, max_length=160)
    category: str = Field(default="Sem categoria", min_length=1, max_length=60)
    kind: Literal["entrada", "fixo", "variável"]
    day: date
    amount: int = Field(strict=True, gt=0, le=99999999999)
    months: int = Field(default=1, ge=1, le=120)
    method: Literal["debit", "credit"] = "debit"
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    card: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")

    @model_validator(mode="after")
    def validate_method(self):
        if self.method == "credit":
            if self.kind == "entrada" or not self.card:
                raise ValueError("Escolha um cartão para o gasto no crédito.")
            self.account = None
        else:
            self.card = None
        return self



def installments(plan, count):
    rows = []
    for offset in range(count):
        year, month = divmod(plan.day.year * 12 + plan.day.month - 1 + offset, 12)
        day = min(plan.day.day, calendar.monthrange(year, month + 1)[1])
        rows.append({**plan.model_dump(exclude={"months", "day"}), "day": date(year, month + 1, day).isoformat()})
    return rows


def validate_plan_destination(read, plan):
    if plan.method == "credit":
        if read("cards", plan.card) is None:
            raise HTTPException(404, "Cartão não encontrado.")
    elif plan.account:
        require_account(read, plan.account)


@router.post("/plans")
def create_plan(plan: Plan):
    key = token_hex(10)
    rows = installments(plan, plan.months)
    def create(read, write):
        validate_plan_destination(read, plan)
        write("plans", key, {"rows": rows})
    atomic(local_enabled(), create)
    return {"id": key}


class ReceiptPair(BaseModel):
    request_id: UUID
    first: Plan
    second: Plan

    @model_validator(mode="after")
    def validate_receipts(self):
        if self.first.kind != "entrada" or self.second.kind != "entrada":
            raise ValueError("Selecione dois recebimentos.")
        if self.first.day == self.second.day:
            raise ValueError("Escolha duas datas diferentes.")
        return self


@router.post("/plans/receipts")
def create_receipts(pair: ReceiptPair):
    keys = [pair.request_id.hex + suffix for suffix in ("a", "b")]
    def create(read, write):
        existing = [read("plans", key) for key in keys]
        if all(existing):
            return
        if any(existing):
            raise HTTPException(409, "Cadastro incompleto. Atualize a agenda.")
        for plan in (pair.first, pair.second):
            validate_plan_destination(read, plan)
        for key, plan in zip(keys, (pair.first, pair.second)):
            write("plans", key, {"rows": installments(plan, plan.months)})
    atomic(local_enabled(), create)
    return {"ids": keys}


def occurrence(read, key, index):
    plan = read("plans", key)
    if plan is None or not 0 <= index < len(plan["rows"]):
        raise HTTPException(404, "Parcela não encontrada.")
    if plan["rows"][index].get("settled"):
        raise HTTPException(409, "Esta parcela já foi liquidada.")
    return plan


@router.put("/plans/{key}/{index}")
def revise_plan(key: str, index: int, plan: Plan, following: bool = False):
    def revise(read, write):
        series = occurrence(read, key, index)
        validate_plan_destination(read, plan)
        count = len(series["rows"]) - index if following else 1
        for pos, row in enumerate(installments(plan, count), index):
            if not series["rows"][pos].get("settled"):
                series["rows"][pos] = row
        write("plans", key, series)
    atomic(local_enabled(), revise)
    return {"id": key}


class Settlement(BaseModel):
    account: str = Field(pattern=r"^[A-Za-z0-9]{20}$")
    day: date


class PlanSettlement(BaseModel):
    amount: int | None = Field(default=None, strict=True, gt=0, le=99999999999)
    method: Literal["debit", "credit"] = "debit"
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    card: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    day: date


@router.post("/plans/{key}/{index}/settle")
def settle(key: str, index: int, payment: PlanSettlement):
    def pay(read, write):
        series = occurrence(read, key, index)
        row = series["rows"][index]
        entry_id = token_hex(10)
        method = getattr(payment, "method", "debit")
        actual_amount = getattr(payment, "amount", None)
        if actual_amount is not None and row["kind"] != "entrada":
            raise HTTPException(422, "O valor recebido só se aplica a recebimentos.")
        received_amount = actual_amount if actual_amount is not None else row["amount"]
        if row["kind"] == "entrada" and payment.day > datetime.now(ZoneInfo("America/Bahia")).date():
            raise HTTPException(422, "Informe a data em que o recebimento aconteceu.")
        if method == "credit":
            from .cards import Purchase, record_purchase
            if row["kind"] == "entrada" or not payment.card:
                raise HTTPException(422, "Selecione um cartão para registrar o gasto.")
            purchase = Purchase(request_id="00000000-0000-0000-0000-000000000000",
                                description=row["description"], category=row["category"],
                                kind=row["kind"], day=payment.day, amount=row["amount"], installments=1)
            record_purchase(read, write, payment.card, purchase, entry_id)
            row.update(method="credit", card=payment.card, account=None)
        else:
            if not payment.account:
                raise HTTPException(422, "Selecione a conta do pagamento ou recebimento.")
            require_account(read, payment.account)
            write("entries", entry_id, {
                "description": row["description"], "category": row["category"], "kind": row["kind"],
                "amount": received_amount, "account": payment.account, "day": payment.day.isoformat(),
            })
            row.update(method="debit", account=payment.account, card=None)
        row["settled"] = entry_id
        row["settled_day"] = payment.day.isoformat()
        row["settled_amount"] = received_amount
        write("plans", key, series)
    atomic(local_enabled(), pay)
    return {"id": key}


class Budget(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=60)
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: int = Field(strict=True, gt=0, le=99999999999)


@router.put("/budgets")
def set_budget(budget: Budget):
    key = hashlib.sha256(f"{budget.month}/{budget.category.casefold()}".encode()).hexdigest()
    atomic(local_enabled(), lambda read, write: write("budgets", key, budget.model_dump()))
    return {"id": key}


class ImportedEntry(Entry):
    reference: str = Field(min_length=1, max_length=200)


@router.post("/imports")
def import_entries(rows: list[ImportedEntry]):
    if not 1 <= len(rows) <= 400:
        raise HTTPException(422, "Selecione de 1 a 400 linhas por importação.")

    def commit(read, write):
        pending = {}
        for account in {row.account for row in rows}:
            require_account(read, account)
        for row in rows:
            key = hashlib.sha256(f"import/{row.account}/{row.reference}".encode()).hexdigest()
            if key not in pending and read("entries", key) is None and read("purchases", key) is None:
                pending[key] = row.model_dump(mode="json")
        for key, entry in pending.items():
            write("entries", key, entry)
        return {"count": len(pending)}
    return atomic(local_enabled(), commit)


class StatementFile(BaseModel):
    text: str = Field(min_length=1, max_length=2000000)
    format: Literal["csv", "ofx"]


@router.post("/imports/preview")
def preview_statement(file: StatementFile):
    from .statement import parse_statement
    return parse_statement(file.text, file.format == "ofx")
