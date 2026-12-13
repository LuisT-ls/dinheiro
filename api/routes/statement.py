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


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.strip().lower()) if not unicodedata.combining(c))


def csv_records(text):
    first = text.splitlines()[0]
    for row in csv.DictReader(io.StringIO(text), delimiter=";" if ";" in first else ","):
        fields = {normalized(k): v for k, v in row.items() if k}
        yield fields["data"], fields["descricao"], fields["valor"], fields.get("id")


def ofx_records(text):
    blocks = re.split(r"<STMTTRN\s*>", text, flags=re.I)[1:]
    for block in blocks:
        fields = {k.upper(): unescape(v.strip()) for k, v in re.findall(r"<(\w+)>([^<\r\n]+)", block.split("</STMTTRN>")[0])}
        yield fields["DTPOSTED"][:8], fields.get("MEMO") or fields.get("NAME", ""), fields["TRNAMT"], fields.get("FITID")


def parse_statement(text, ofx):
    rows = []
    repetitions = Counter()
    try:
        for index, (raw_day, description, value, reference) in enumerate(
            ofx_records(text) if ofx else csv_records(text.lstrip("\ufeff")), 1
        ):
            if index > 400:
                raise HTTPException(422, "Divida o extrato em arquivos de até 400 movimentações.")
            fmt = "%Y%m%d" if ofx else ("%d/%m/%Y" if "/" in raw_day else "%Y-%m-%d")
            day = datetime.strptime(raw_day.strip(), fmt).date().isoformat()
            raw = value.strip()
            if "," in raw:
                raw = raw.replace(".", "").replace(",", ".")
            cents = Decimal(raw) * 100
            if not cents.is_finite() or cents != int(cents) or not 0 < abs(cents) <= 99999999999:
                raise ValueError()
            description = description.strip() or "Movimento bancário"
            digest = hashlib.sha256(f"{day}|{cents:.0f}|{description}".encode()).hexdigest()
            repetitions[digest] += 1
            rows.append(dict(day=day, description=description[:160], amount=abs(int(cents)),
                             kind="entrada" if cents > 0 else "variável",
                             reference=reference or f"{digest}/{repetitions[digest]}"))
    except (ValueError, InvalidOperation, KeyError, IndexError, AttributeError, csv.Error):
        raise HTTPException(422, f"Confira a data, a descrição e o valor do movimento {len(rows)+1}.")
    if not rows:
        raise HTTPException(422, "Nenhuma movimentação encontrada.")
    return rows
