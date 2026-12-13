import csv
import hashlib
import io
import re
import unicodedata
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html import unescape

from fastapi import HTTPException

DATE_KEYS = ("data", "date", "dt", "data lancamento", "data da compra", "data transacao", "data movimentacao")
DESC_KEYS = ("descricao", "description", "title", "titulo", "historico", "lancamento", "estabelecimento", "memo", "nome", "detalhes")
AMOUNT_KEYS = ("valor", "amount", "valor (r$)", "valor r$", "quantia", "total")
REF_KEYS = ("id", "identificador", "fitid", "codigo", "referencia")


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.strip().lower()) if not unicodedata.combining(c))


def _pick(fields, candidates):
    for key in candidates:
        if key in fields and fields[key] is not None and str(fields[key]).strip() != "":
            return str(fields[key])
    for key, val in fields.items():
        if any(c in key for c in candidates) and val is not None and str(val).strip() != "":
            return str(val)
    return None


def csv_records(text):
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return
    # Skip bank metadata preamble lines until the actual CSV header appears.
    start_idx = 0
    for idx, line in enumerate(lines[:10]):
        norm = normalized(line)
        if any(k in norm for k in ("data", "date")) and any(k in norm for k in ("valor", "amount")):
            start_idx = idx
            break
    content = "\n".join(lines[start_idx:])
    header = lines[start_idx]
    delimiter = ";" if header.count(";") >= header.count(",") and ";" in header else ","
    for row in csv.DictReader(io.StringIO(content), delimiter=delimiter):
        fields = {normalized(k): v for k, v in row.items() if k}
        raw_day = _pick(fields, DATE_KEYS)
        raw_desc = _pick(fields, DESC_KEYS)
        raw_val = _pick(fields, AMOUNT_KEYS)
        raw_ref = _pick(fields, REF_KEYS)
        if not raw_day and not raw_val:
            continue
        if raw_day is None or raw_desc is None or raw_val is None:
            raise KeyError("Colunas obrigatórias ausentes.")
        yield raw_day, raw_desc, raw_val, raw_ref


def ofx_records(text):
    blocks = re.split(r"<STMTTRN\s*>", text, flags=re.I)[1:]
    for block in blocks:
        fields = {k.upper(): unescape(v.strip()) for k, v in re.findall(r"<(\w+)>([^<\r\n]+)", block.split("</STMTTRN>")[0])}
        yield fields["DTPOSTED"][:8], fields.get("MEMO") or fields.get("NAME", ""), fields["TRNAMT"], fields.get("FITID")


def _parse_date(raw_day: str, ofx: bool) -> str:
    clean = raw_day.strip().split(" ")[0]
    if ofx:
        return datetime.strptime(clean[:8], "%Y%m%d").date().isoformat()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(clean, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Data inválida: {raw_day}")


def _parse_amount_cents(raw_value: str) -> Decimal:
    raw = raw_value.strip().replace("R$", "").replace("\xa0", "").replace(" ", "")
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    return Decimal(raw) * 100


def parse_statement(text, ofx, card_mode=False):
    rows = []
    repetitions = Counter()
    try:
        for index, (raw_day, description, value, reference) in enumerate(
            ofx_records(text) if ofx else csv_records(text.lstrip("\ufeff")), 1
        ):
            if index > 400:
                raise HTTPException(422, "Divida o extrato em arquivos de até 400 movimentações.")
            day = _parse_date(raw_day, ofx)
            cents = _parse_amount_cents(value)
            if not cents.is_finite() or cents != int(cents) or not 0 < abs(cents) <= 99999999999:
                raise ValueError()
            description = description.strip() or ("Compra no cartão" if card_mode else "Movimento bancário")
            # In credit card CSV exports (e.g., Nubank), purchases are positive and bill payments/credits are negative.
            if card_mode:
                if not ofx and cents < 0:
                    continue
                if ofx and cents > 0:
                    continue
                kind = "variável"
            else:
                kind = "entrada" if cents > 0 else "variável"
            digest = hashlib.sha256(f"{day}|{abs(cents):.0f}|{description}".encode()).hexdigest()
            repetitions[digest] += 1
            rows.append(dict(
                day=day,
                description=description[:160],
                amount=abs(int(cents)),
                kind=kind,
                category="Sem categoria",
                reference=reference or f"{digest}/{repetitions[digest]}",
            ))
    except HTTPException:
        raise
    except (ValueError, InvalidOperation, KeyError, IndexError, AttributeError, csv.Error):
        raise HTTPException(422, f"Confira a data, a descrição e o valor do movimento {len(rows)+1}.")
    if not rows:
        raise HTTPException(422, "Nenhuma movimentação encontrada.")
    return rows
