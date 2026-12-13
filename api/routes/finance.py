import os
import calendar
import hashlib
from secrets import token_hex
from uuid import UUID
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any, Literal

from google.cloud import firestore
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .finance_store import atomic
from . import local_finance
from ..config import db
from ..rate_limit import enforce_rate_limit
from ..security import require_authenticated_user

router = APIRouter(prefix="/finance", dependencies=[Depends(require_authenticated_user)])

COLLECTIONS = (
    "accounts", "entries", "plans", "budgets", "cards", "purchases",
    "invoices", "goals", "rules", "investments", "debts", "sinking_funds",
    "assistant_profile", "assistant_messages", "assistant_notes",
)
AccountType = Literal["checking", "wallet", "savings", "investment", "benefits"]
EntryScope = Literal["pessoal", "profissional"]
Currency = Literal["BRL", "USD", "EUR"]
TaxCategory = Literal["saude", "educacao", "previdencia", "livro_caixa", "dependente", "outros"]


class EntrySplit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=60)
    amount: int = Field(strict=True, gt=0, le=99999999999)
    description: str | None = Field(default=None, max_length=120)


def _clean_tags(value: list[str] | None) -> list[str]:
    if not value:
        return []
    seen = set()
    cleaned = []
    for item in value:
        tag = str(item).strip().lstrip("#")[:30]
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            cleaned.append(tag)
    return cleaned[:10]


def _dump_entry_fields(model: BaseModel) -> dict:
    data = model.model_dump(mode="json", exclude_none=True)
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
    return data


class Account(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    archived: bool = False
    opening: int = Field(strict=True, ge=-99999999999, le=99999999999)
    type: AccountType = "checking"
    currency: Currency = "BRL"


class Entry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    account: str = Field(pattern=r"^[A-Za-z0-9]{20}$")
    category: str = Field(default="Sem categoria", min_length=1, max_length=60)
    day: date
    description: str = Field(min_length=1, max_length=160)
    kind: Literal["entrada", "fixo", "variável"]
    amount: int = Field(strict=True, gt=0, le=99999999999)
    notes: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list)
    scope: EntryScope = "pessoal"
    quote_id: str | None = Field(default=None, max_length=80)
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
    def validate_splits_and_reimbursable(self):
        if self.splits:
            if sum(s.amount for s in self.splits) != self.amount:
                raise ValueError("A soma da divisão por categorias deve ser igual ao valor total.")
        if self.reimbursable is not None and self.reimbursable > self.amount:
            raise ValueError("O valor reembolsável não pode ser maior que o lançamento.")
        return self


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
        for name in COLLECTIONS
    }


class RestoreBackup(BaseModel):
    version: int = Field(default=1, ge=1, le=2)
    mode: Literal["merge", "replace"] = "merge"
    data: dict[str, Any]


@router.post("/restore")
def restore_backup(payload: RestoreBackup):
    def apply(read, write):
        counts = {}
        existing_all = {name: read(name, None) for name in COLLECTIONS} if payload.mode == "replace" else {}
        if payload.mode == "replace":
            for name, docs in existing_all.items():
                for doc_id in docs:
                    write(name, doc_id, None)
        for name in COLLECTIONS:
            items = payload.data.get(name, [])
            if not isinstance(items, list):
                continue
            restored = 0
            for item in items[:5000]:
                if not isinstance(item, dict):
                    continue
                doc_id = str(item.get("id") or token_hex(10))[:128]
                body = {k: v for k, v in item.items() if k != "id"}
                write(name, doc_id, body)
                restored += 1
            counts[name] = restored
        return {"restored": counts, "total": sum(counts.values())}

    return atomic(local_enabled(), apply)


@router.get("/export")
def export_backup():
    data = ledger()
    return {
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        **{name: data.get(name, []) for name in COLLECTIONS},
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
    payload = _dump_entry_fields(entry)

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
        merged = {k: v for k, v in previous.items() if k in ("reference", "quote_id")}
        merged.update(payload)
        write("entries", key, merged)
        return {**merged, "id": key}

    return atomic(local_enabled(), change)


@router.put("/entries/{identifier}")
def update_entry(identifier: str, entry: Transfer | Entry):
    return persist_entry(entry, identifier)


@router.delete("/entries/{identifier}")
def delete_entry(identifier: str):
    def remove(read, write):
        previous = read("entries", identifier)
        if previous is None:
            raise HTTPException(404, "Lançamento não encontrado.")
        if previous.get("invoice"):
            raise HTTPException(409, "Estorne o pagamento diretamente na fatura do cartão.")
        plans = read("plans", None)
        write("entries", identifier, None)
        for plan_id, plan in plans.items():
            changed = False
            for row in plan["rows"]:
                if row.get("settled") == identifier:
                    row.pop("settled", None)
                    row.pop("settled_day", None)
                    row.pop("settled_amount", None)
                    changed = True
            if changed:
                write("plans", plan_id, plan)

    atomic(local_enabled(), remove)
    return {"id": identifier}


class BulkEntryAction(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    ids: list[str] = Field(min_length=1, max_length=200)
    sources: dict[str, Literal["entries", "purchases"]] = Field(default_factory=dict)
    action: Literal["update", "delete"]
    category: str | None = Field(default=None, min_length=1, max_length=60)
    kind: Literal["entrada", "fixo", "variável"] | None = None
    scope: EntryScope | None = None
    add_tags: list[str] = Field(default_factory=list)

    @field_validator("add_tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)


@router.post("/entries/bulk")
def bulk_entries(payload: BulkEntryAction):
    def apply(read, write):
        from .cards import remove_purchase_staged, revert_settled_plans_staged

        pending = {}

        def staged_read(kind, key):
            if (kind, key) in pending:
                return pending[kind, key]
            return read(kind, key)

        def staged_write(kind, key, value):
            pending[kind, key] = value

        # Pre-read plans once if deleting so Firestore transactions read before writing.
        plans_snapshot = read("plans", None) if payload.action == "delete" else {}

        processed = 0
        skipped = 0
        for item_id in dict.fromkeys(payload.ids):
            source = payload.sources.get(item_id, "entries")
            record = staged_read(source, item_id)
            if record is None:
                other = "purchases" if source == "entries" else "entries"
                record = staged_read(other, item_id)
                if record is None:
                    skipped += 1
                    continue
                source = other

            if source == "entries" and record.get("invoice"):
                skipped += 1
                continue

            if payload.action == "delete":
                if source == "purchases":
                    try:
                        remove_purchase_staged(read, staged_read, staged_write, item_id, record)
                    except HTTPException:
                        skipped += 1
                        continue
                else:
                    staged_write("entries", item_id, None)
                for plan_id, plan in plans_snapshot.items():
                    changed = False
                    for row in plan["rows"]:
                        if row.get("settled") == item_id:
                            row.pop("settled", None)
                            row.pop("settled_day", None)
                            row.pop("settled_amount", None)
                            changed = True
                    if changed:
                        staged_write("plans", plan_id, plan)
                processed += 1
            else:
                updated = {**record}
                if payload.category and updated.get("kind") != "transferência":
                    updated["category"] = payload.category
                if payload.kind and updated.get("kind") != "transferência":
                    if source == "purchases" and payload.kind == "entrada":
                        pass
                    else:
                        updated["kind"] = payload.kind
                if payload.scope:
                    if payload.scope == "pessoal":
                        updated.pop("scope", None)
                    else:
                        updated["scope"] = payload.scope
                if payload.add_tags:
                    updated["tags"] = _clean_tags([*(updated.get("tags") or []), *payload.add_tags])
                staged_write(source, item_id, updated)
                processed += 1

        for (kind, key), value in pending.items():
            write(kind, key, value)
        return {"count": processed, "skipped": skipped}

    return atomic(local_enabled(), apply)


class ReconcileAccount(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    target_balance: int = Field(strict=True, ge=-99999999999, le=99999999999)
    day: date
    description: str = Field(default="Ajuste de conciliação", min_length=1, max_length=160)


@router.post("/accounts/{identifier}/reconcile")
def reconcile_account(identifier: str, payload: ReconcileAccount):
    def apply(read, write):
        account = read("accounts", identifier)
        if account is None or account.get("archived"):
            raise HTTPException(409, "Selecione uma conta ativa.")
        entries = read("entries", None)
        current = account.get("opening", 0)
        for entry in entries.values():
            if entry.get("account") == identifier:
                current += entry["amount"] if entry["kind"] == "entrada" else -entry["amount"]
            if entry.get("kind") == "transferência" and entry.get("destination") == identifier:
                current += entry["amount"]
        diff = payload.target_balance - current
        if diff == 0:
            return {"adjusted": False, "diff": 0, "balance": current}
        key = token_hex(10)
        entry_data = {
            "account": identifier,
            "category": "Ajuste",
            "day": payload.day.isoformat(),
            "description": payload.description,
            "kind": "entrada" if diff > 0 else "variável",
            "amount": abs(diff),
        }
        write("entries", key, entry_data)
        return {"adjusted": True, "diff": diff, "balance": payload.target_balance, "entry": {**entry_data, "id": key}}

    return atomic(local_enabled(), apply)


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
    notes: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list)
    scope: EntryScope = "pessoal"
    quote_id: str | None = Field(default=None, max_length=80)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)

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
    base = plan.model_dump(exclude={"months", "day"}, exclude_none=True)
    if not base.get("tags"):
        base.pop("tags", None)
    if base.get("scope") == "pessoal":
        base.pop("scope", None)
    if "account" not in base:
        base["account"] = plan.account
    if "card" not in base:
        base["card"] = plan.card
    for offset in range(count):
        year, month = divmod(plan.day.year * 12 + plan.day.month - 1 + offset, 12)
        day = min(plan.day.day, calendar.monthrange(year, month + 1)[1])
        rows.append({**base, "day": date(year, month + 1, day).isoformat()})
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


@router.delete("/plans/{key}/{index}")
def delete_plan_occurrence(key: str, index: int, following: bool = False):
    def remove(read, write):
        series = occurrence(read, key, index)
        kept = []
        for pos, row in enumerate(series["rows"]):
            if pos == index or (following and pos > index and not row.get("settled")):
                continue
            kept.append(row)
        if kept:
            write("plans", key, {"rows": kept})
        else:
            write("plans", key, None)

    atomic(local_enabled(), remove)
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
        effective_amount = actual_amount if actual_amount is not None else row["amount"]
        if row["kind"] == "entrada" and payment.day > datetime.now(ZoneInfo("America/Bahia")).date():
            raise HTTPException(422, "Informe a data em que o recebimento aconteceu.")
        extras = {k: row[k] for k in ("notes", "tags", "scope", "quote_id") if row.get(k)}
        if method == "credit":
            from .cards import Purchase, record_purchase
            if row["kind"] == "entrada" or not payment.card:
                raise HTTPException(422, "Selecione um cartão para registrar o gasto.")
            purchase = Purchase(
                request_id="00000000-0000-0000-0000-000000000000",
                description=row["description"],
                category=row["category"],
                kind=row["kind"],
                day=payment.day,
                amount=effective_amount,
                installments=1,
                notes=row.get("notes"),
                tags=row.get("tags") or [],
                scope=row.get("scope") or "pessoal",
            )
            record_purchase(read, write, payment.card, purchase, entry_id)
            row.update(method="credit", card=payment.card, account=None)
        else:
            if not payment.account:
                raise HTTPException(422, "Selecione a conta do pagamento ou recebimento.")
            require_account(read, payment.account)
            write("entries", entry_id, {
                "description": row["description"],
                "category": row["category"],
                "kind": row["kind"],
                "amount": effective_amount,
                "account": payment.account,
                "day": payment.day.isoformat(),
                **extras,
            })
            row.update(method="debit", account=payment.account, card=None)
        row["settled"] = entry_id
        row["settled_day"] = payment.day.isoformat()
        row["settled_amount"] = effective_amount
        write("plans", key, series)

    atomic(local_enabled(), pay)
    return {"id": key}


@router.post("/plans/{key}/{index}/unsettle")
def unsettle(key: str, index: int):
    def revert(read, write):
        from .cards import remove_purchase_staged

        pending = {}

        def staged_read(kind, k):
            if (kind, k) in pending:
                return pending[kind, k]
            return read(kind, k)

        def staged_write(kind, k, value):
            pending[kind, k] = value

        series = staged_read("plans", key)
        if series is None or not 0 <= index < len(series["rows"]):
            raise HTTPException(404, "Parcela não encontrada.")
        row = series["rows"][index]
        settled_id = row.get("settled")
        if not settled_id:
            raise HTTPException(409, "Esta parcela não está liquidada.")

        if staged_read("entries", settled_id) is not None:
            staged_write("entries", settled_id, None)
        elif staged_read("purchases", settled_id) is not None:
            remove_purchase_staged(read, staged_read, staged_write, settled_id)

        row.pop("settled", None)
        row.pop("settled_day", None)
        row.pop("settled_amount", None)
        staged_write("plans", key, series)

        for (kind, k), value in pending.items():
            write(kind, k, value)

    atomic(local_enabled(), revert)
    return {"id": key}


class Budget(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=60)
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: int = Field(strict=True, gt=0, le=99999999999)
    rollover: bool = False


@router.put("/budgets")
def set_budget(budget: Budget):
    key = hashlib.sha256(f"{budget.month}/{budget.category.casefold()}".encode()).hexdigest()
    atomic(local_enabled(), lambda read, write: write("budgets", key, budget.model_dump()))
    return {"id": key}


@router.delete("/budgets/{identifier}")
def delete_budget(identifier: str):
    def remove(read, write):
        if read("budgets", identifier) is None:
            raise HTTPException(404, "Limite não encontrado.")
        write("budgets", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


class BudgetCopy(BaseModel):
    source_month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    target_month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    overwrite: bool = False


@router.post("/budgets/copy")
def copy_budgets(payload: BudgetCopy):
    if payload.source_month == payload.target_month:
        raise HTTPException(422, "Escolha meses diferentes para copiar.")

    def copy(read, write):
        all_budgets = read("budgets", None)
        source_items = [b for b in all_budgets.values() if b.get("month") == payload.source_month]
        count = 0
        for item in source_items:
            key = hashlib.sha256(f"{payload.target_month}/{item['category'].casefold()}".encode()).hexdigest()
            if not payload.overwrite and key in all_budgets:
                continue
            write("budgets", key, {
                "category": item["category"],
                "month": payload.target_month,
                "amount": item["amount"],
                "rollover": bool(item.get("rollover", False)),
            })
            count += 1
        return {"count": count}

    return atomic(local_enabled(), copy)


class Goal(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    target: int = Field(strict=True, gt=0, le=99999999999)
    current: int = Field(default=0, strict=True, ge=0, le=99999999999)
    deadline: date | None = None
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    notes: str | None = Field(default=None, max_length=300)
    archived: bool = False


class GoalContribution(BaseModel):
    amount: int = Field(strict=True, ge=-99999999999, le=99999999999)
    day: date | None = None
    from_account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{20}$")
    record_transfer: bool = False

    @model_validator(mode="after")
    def non_zero(self):
        if self.amount == 0:
            raise ValueError("Informe um valor diferente de zero.")
        return self


@router.post("/goals", status_code=201)
def create_goal(goal: Goal):
    key = token_hex(10)

    def record(read, write):
        if goal.account:
            require_account(read, goal.account)
        data = goal.model_dump(mode="json")
        write("goals", key, data)
        return {**data, "id": key}

    return atomic(local_enabled(), record)


@router.put("/goals/{identifier}")
def update_goal(identifier: str, goal: Goal):
    def record(read, write):
        existing = read("goals", identifier)
        if existing is None:
            raise HTTPException(404, "Meta não encontrada.")
        if goal.account:
            require_account(read, goal.account, (existing.get("account"),))
        data = goal.model_dump(mode="json")
        write("goals", identifier, data)
        return {**data, "id": identifier}

    return atomic(local_enabled(), record)


@router.delete("/goals/{identifier}")
def delete_goal(identifier: str):
    def remove(read, write):
        if read("goals", identifier) is None:
            raise HTTPException(404, "Meta não encontrada.")
        write("goals", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


@router.post("/goals/{identifier}/contribute")
def contribute_goal(identifier: str, contribution: GoalContribution):
    def apply(read, write):
        goal = read("goals", identifier)
        if goal is None:
            raise HTTPException(404, "Meta não encontrada.")
        next_current = goal.get("current", 0) + contribution.amount
        if next_current < 0:
            raise HTTPException(422, "O resgate não pode exceder o valor acumulado na meta.")
        updated_goal = {**goal, "current": next_current}

        should_transfer = (
            contribution.record_transfer
            and contribution.from_account
            and goal.get("account")
            and contribution.from_account != goal["account"]
        )
        if should_transfer:
            require_account(read, contribution.from_account)
            require_account(read, goal["account"])
            origin = contribution.from_account if contribution.amount > 0 else goal["account"]
            dest = goal["account"] if contribution.amount > 0 else contribution.from_account
            tx_day = (contribution.day or datetime.now(ZoneInfo("America/Bahia")).date()).isoformat()
            write("entries", token_hex(10), {
                "account": origin,
                "destination": dest,
                "kind": "transferência",
                "category": "Metas",
                "day": tx_day,
                "description": ("Aporte · " if contribution.amount > 0 else "Resgate · ") + goal["name"],
                "amount": abs(contribution.amount),
            })

        write("goals", identifier, updated_goal)
        return {**updated_goal, "id": identifier}

    return atomic(local_enabled(), apply)


class CategoryRule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    pattern: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=60)
    kind: Literal["entrada", "fixo", "variável"] | None = None
    scope: EntryScope | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value):
        return _clean_tags(value)


@router.post("/rules", status_code=201)
def create_rule(rule: CategoryRule):
    key = token_hex(10)

    def record(read, write):
        data = rule.model_dump(mode="json")
        write("rules", key, data)
        return {**data, "id": key}

    return atomic(local_enabled(), record)


@router.put("/rules/{identifier}")
def update_rule(identifier: str, rule: CategoryRule):
    def record(read, write):
        if read("rules", identifier) is None:
            raise HTTPException(404, "Regra não encontrada.")
        data = rule.model_dump(mode="json")
        write("rules", identifier, data)
        return {**data, "id": identifier}

    return atomic(local_enabled(), record)


@router.delete("/rules/{identifier}")
def delete_rule(identifier: str):
    def remove(read, write):
        if read("rules", identifier) is None:
            raise HTTPException(404, "Regra não encontrada.")
        write("rules", identifier, None)

    atomic(local_enabled(), remove)
    return {"id": identifier}


def _match_rule(description: str, rules: list[dict]) -> dict | None:
    needle = description.casefold()
    for rule in rules:
        pattern = (rule.get("pattern") or "").strip().casefold()
        if pattern and pattern in needle:
            return rule
    return None


@router.post("/rules/apply")
def apply_rules():
    def apply(read, write):
        rules_list = list(read("rules", None).values())
        if not rules_list:
            return {"updated": 0}
        entries = read("entries", None)
        purchases = read("purchases", None)
        updated = 0
        for source_name, records in (("entries", entries), ("purchases", purchases)):
            for rec_id, rec in records.items():
                if rec.get("invoice") or rec.get("kind") == "transferência":
                    continue
                if (rec.get("category") or "Sem categoria") != "Sem categoria":
                    continue
                matched = _match_rule(rec.get("description", ""), rules_list)
                if not matched:
                    continue
                next_rec = {**rec, "category": matched["category"]}
                if matched.get("kind") and not (source_name == "purchases" and matched["kind"] == "entrada"):
                    next_rec["kind"] = matched["kind"]
                if matched.get("scope"):
                    if matched["scope"] == "pessoal":
                        next_rec.pop("scope", None)
                    else:
                        next_rec["scope"] = matched["scope"]
                if matched.get("tags"):
                    next_rec["tags"] = _clean_tags([*(next_rec.get("tags") or []), *matched["tags"]])
                write(source_name, rec_id, next_rec)
                updated += 1
        return {"updated": updated}

    return atomic(local_enabled(), apply)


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
                pending[key] = _dump_entry_fields(row)
        for key, entry in pending.items():
            write("entries", key, entry)
        return {"count": len(pending)}

    return atomic(local_enabled(), commit)


class StatementFile(BaseModel):
    text: str = Field(min_length=1, max_length=2000000)
    format: Literal["csv", "ofx"]
    target: Literal["bank", "card"] = "bank"


@router.post("/imports/preview")
def preview_statement(file: StatementFile):
    from .statement import parse_statement
    return parse_statement(file.text, file.format == "ofx", card_mode=file.target == "card")


class SmartEntryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=2, max_length=500)


@router.post("/ai/parse-entry")
def parse_smart_entry(request: Request, payload: SmartEntryRequest):
    enforce_rate_limit(request, "finance-ai-parse", limit=30, window_seconds=60)
    from ..services.gemini_service import interpretar_lancamento_financeiro

    data = ledger()
    active_accounts = [a for a in data.get("accounts", []) if not a.get("archived")]
    cards_list = data.get("cards", [])
    rules_list = data.get("rules", [])
    categories = sorted({
        "Alimentação", "Moradia", "Transporte", "Saúde", "Lazer", "Assinaturas",
        "Educação", "Compras", "Salário", "Serviços", "Investimentos",
        *(b.get("category", "") for b in data.get("budgets", []) if b.get("category")),
        *(e.get("category", "") for e in data.get("entries", []) if e.get("category") and e.get("category") != "Sem categoria"),
        *(p.get("category", "") for p in data.get("purchases", []) if p.get("category") and p.get("category") != "Sem categoria"),
    })
    today = datetime.now(ZoneInfo("America/Bahia")).date().isoformat()
    return interpretar_lancamento_financeiro(
        payload.text,
        accounts=active_accounts,
        cards=cards_list,
        categories=categories,
        rules=rules_list,
        today=today,
    )
