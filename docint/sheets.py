"""XLSX / XLS / CSV. Three shapes are recognised per sheet:
  * register   - one row per invoice
  * item table - one row per line item, grouped by invoice number
  * form       - an invoice laid out on a sheet (labels next to values): goes to the same extractor as PDFs
"""
import csv
import io
import re
from collections import Counter
from datetime import date, datetime

from .config import settings
from .errors import PermanentError
from .extract_rules import FIELDS, _norm
from .files import check_zip
from .layout import Word
from .normalize import find_currency, invoice_key, money, parse_date, parse_number, qty

SYN = {
    "invoice_number": "invoice number,invoice no,invoice,invoice id,inv no,inv number,invoice #,inv #,bill no,bill number,receipt no,document number,document no,invoice ref,invoiceno,invoicenumber,inv",
    "invoice_date": "invoice date,date,issue date,bill date,document date,date issued,inv date,invoicedate",
    "supplier_name": "supplier,supplier name,vendor,vendor name,seller,from,seller name,payee",
    "customer_name": "customer,customer name,client,buyer,bill to,client name,buyer name,sold to",
    "currency": "currency,curr,ccy,currency code",
    "subtotal": "subtotal,sub total,net,net amount,net total,taxable amount,amount before tax,amount excl tax,amount excl vat",
    "tax": "tax,vat,gst,tax amount,vat amount,gst amount,sales tax,total tax",
    "discount": "discount,discount amount",
    "shipping": "shipping,freight,delivery,shipping cost,delivery charge",
    "total": "total,grand total,total amount,invoice total,amount due,gross,gross amount,total due,invoice amount,total incl tax,total incl vat",
    "description": "description,item,item description,product,product name,service,particulars,details,line description",
    "quantity": "qty,quantity,units,hours",
    "unit_price": "unit price,price,rate,unit cost,unitprice",
    "amount": "amount,line total,line amount,extended price,line value,item total,linetotal",
}
HEAD = {n: k for k, ns in SYN.items() for n in ns.split(",")}
ITEM_KEYS = {"description", "quantity", "unit_price"}


# ---------------------------------------------------------------- loading
def load(path, kind):
    """Yields (sheet_name, rows, notes)."""
    if kind == "csv":
        rows, notes = _csv(path)
        yield "CSV", rows, notes
    elif kind == "xlsx":
        yield from _xlsx(path)
    else:
        yield from _xls(path)


def _limit(rows, notes):
    out = []
    for r in rows:
        if len(out) >= settings.max_sheet_rows:
            raise PermanentError("too_large", f"A sheet has more than {settings.max_sheet_rows} rows.")
        out.append(list(r[:200]))
    while out and all(v in (None, "") for v in out[-1]):
        out.pop()
    return out


def _csv(path):
    data = path.read_bytes()
    notes = []
    for enc in (("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1")):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise PermanentError("corrupted", "The CSV text encoding could not be read.")
    if enc not in ("utf-8-sig", "utf-16"):
        notes.append(f"Decoded as {enc}; check accented characters.")
    sample = "\n".join(text.splitlines()[:30])
    delim = max(",;\t|", key=lambda d: _consistency(sample, d))
    csv.field_size_limit(1_000_000)
    try:
        rows = _limit(csv.reader(io.StringIO(text, newline=""), delimiter=delim), notes)
    except csv.Error as e:
        raise PermanentError("corrupted", f"The CSV could not be parsed: {e}")
    if not rows:
        raise PermanentError("empty_file", "The CSV has no rows.")
    return rows, notes


def _consistency(sample, d):
    counts = [len(r) for r in csv.reader(io.StringIO(sample), delimiter=d) if r]
    if not counts:
        return 0
    n, freq = Counter(counts).most_common(1)[0]
    return 0 if n < 2 else n * freq / len(counts) + freq / len(counts)


def _xlsx(path):
    import openpyxl
    check_zip(str(path))
    try:
        wb = openpyxl.load_workbook(open(path, "rb"), read_only=True, data_only=True)   # stored files have no extension
    except Exception:
        raise PermanentError("corrupted", "The workbook is damaged and cannot be opened.")
    try:
        for ws in wb.worksheets:
            ws.reset_dimensions()                      # stored dimensions can be wrong or huge
            notes = [] if ws.sheet_state == "visible" else ["Hidden sheet"]
            yield ws.title, _limit(ws.iter_rows(values_only=True), notes), notes
    except PermanentError:
        raise
    except Exception:
        raise PermanentError("corrupted", "The workbook is damaged and cannot be read.")
    finally:
        wb.close()


def _xls(path):
    import xlrd
    try:
        wb = xlrd.open_workbook(str(path), on_demand=True, logfile=io.StringIO())
        for sh in wb.sheets():
            rows = []
            for r in range(sh.nrows):
                row = []
                for c in sh.row(r):
                    if c.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate_as_datetime(c.value, wb.datemode))
                        except Exception:
                            row.append(None)
                    elif c.ctype in (xlrd.XL_CELL_ERROR, xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        row.append(None)
                    else:
                        row.append(c.value)
                rows.append(row)
            yield sh.name, _limit(rows, []), []
    except PermanentError:
        raise
    except xlrd.XLRDError as e:
        if "encrypt" in str(e).lower():
            raise PermanentError("encrypted", "The workbook is password-protected.")
        raise PermanentError("corrupted", "The workbook is damaged and cannot be opened.")
    except Exception:
        raise PermanentError("corrupted", "The workbook is damaged and cannot be read.")


# ---------------------------------------------------------------- interpretation
def cell_text(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return format(round(v, 6), "f").rstrip("0").rstrip(".") if v == v else ""
    return str(v).strip()


def sheet_text(rows):
    return "\n".join(t for t in (" | ".join(c for c in map(cell_text, r) if c) for r in rows) if t)


def find_table(rows):
    """(header_row_index, {column_index: field}) for a sheet with an invoice-number column, else None."""
    for i, row in enumerate(rows[:40]):
        cols, used = {}, set()
        filled = 0
        for j, v in enumerate(row):
            name = _norm(cell_text(v))
            if not name:
                continue
            filled += 1
            key = HEAD.get(name) or HEAD.get(re.sub(r"\s*\(?\b(usd|eur|gbp|bdt|inr|tk)\b\)?$", "", name))
            if key and key not in used:
                cols[j] = key
                used.add(key)
        if "invoice_number" in used and len(used) >= 3 and len(cols) >= .4 * filled:
            if ITEM_KEYS & used and "amount" not in used and "total" in used and not {"subtotal", "tax"} & used:
                j = next(j for j, k in cols.items() if k == "total")
                cols[j] = "amount"                     # in a pure item table, 'Total' is the line total
            elif not ITEM_KEYS & used and "amount" in used:
                j = next(j for j, k in cols.items() if k == "amount")
                if "total" not in used:
                    cols[j] = "total"                  # in a register, 'Amount' is the invoice total
                else:
                    del cols[j]
            return i, cols
    return None


def read_table(rows, header, cols, sheet_no, sheet_name):
    """Rows -> records, grouped by invoice number (and supplier, when present)."""
    is_items = bool(ITEM_KEYS & set(cols.values()))
    inv = next(j for j, k in cols.items() if k == "invoice_number")
    sup = next((j for j, k in cols.items() if k == "supplier_name"), None)
    groups, order, last = {}, [], None
    for r in range(header + 1, len(rows)):
        row = rows[r]
        get = lambda j: row[j] if j is not None and j < len(row) else None
        number = cell_text(get(inv))
        if not any(cell_text(v) for v in row):
            continue
        if re.match(r"(?i)^(grand\s+|sub\s*)?totals?\b", number or next((cell_text(v) for v in row if cell_text(v)), "")):
            continue                                   # footer row
        if is_items and not number and last:
            key = last                                 # merged / blank-down invoice number
        elif is_items and number:
            key = (invoice_key(number), cell_text(get(sup)).lower())
        else:
            key = ("row", r)
        last = key
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((r, {k: get(j) for j, k in cols.items()}))
    return [_record(groups[k], is_items, sheet_no, sheet_name) for k in order]


def _record(members, is_items, sheet_no, sheet_name):
    fields, items, notes = dict.fromkeys(FIELDS), [], []
    for f in FIELDS:
        seen = []
        for r, vals in members:
            raw = vals.get(f)
            if cell_text(raw) == "":
                continue
            amb = False
            if f == "invoice_date":
                v, amb = parse_date(raw, settings.day_first)
            elif f in ("subtotal", "tax", "discount", "shipping", "total"):
                v = money(parse_number(raw))
                v = v.lstrip("-") if v and f == "discount" else v
            elif f == "currency":
                v = find_currency(cell_text(raw).upper())[0]
            else:
                v = cell_text(raw)
            if v is None:
                notes.append(("unreadable_value", f, f"Row {r + 1}: '{cell_text(raw)[:40]}' is not a valid {f.replace('_', ' ')}."))
                continue
            seen.append((v, amb, r, cell_text(raw)))
        if seen:
            v, amb, r, raw = seen[0]
            distinct = {s[0] for s in seen}
            if len(distinct) > 1:
                notes.append(("conflicting_values", f, f"Rows of this invoice disagree on {f.replace('_', ' ')}: {', '.join(sorted(distinct))[:100]}."))
            fields[f] = {"value": v, "confidence": .7 if amb else (.5 if len(distinct) > 1 else .99), "page": sheet_no, "ambiguous": amb,
                         "evidence": f"{sheet_name}, row {r + 1}: {raw}"[:160], "source": "sheet"}
    if fields["currency"] is None:
        for r, vals in members:
            code, sure, ev = find_currency(" ".join(cell_text(vals.get(k)) for k in ("total", "subtotal", "amount", "unit_price")))
            if code:
                fields["currency"] = {"value": code, "confidence": .9 if sure else .65, "page": sheet_no, "ambiguous": not sure,
                                      "evidence": f"{sheet_name}, row {r + 1}: {ev}", "source": "sheet"}
                break
    if is_items:
        for r, vals in members:
            it = {"description": cell_text(vals.get("description")) or None, "quantity": qty(parse_number(vals.get("quantity"))),
                  "unit_price": money(parse_number(vals.get("unit_price"))), "amount": money(parse_number(vals.get("amount"))),
                  "confidence": .99, "page": sheet_no}
            for k in ("quantity", "unit_price", "amount"):
                if it[k] is None and cell_text(vals.get(k)):
                    notes.append(("unreadable_value", "line_items", f"Row {r + 1}: '{cell_text(vals[k])[:40]}' is not a valid {k.replace('_', ' ')}."))
            if any(it[k] for k in ("description", "quantity", "unit_price", "amount")):
                items.append(it)
    return {"fields": fields, "line_items": items, "notes": notes,
            "record_type": "invoice" if is_items else "register_row"}


def as_words(rows):
    """A form-like sheet as positioned words, so the document extractor can read it."""
    out = []
    for i, row in enumerate(rows[:3000]):
        for j, v in enumerate(row):
            x = j * 400.0
            for tok in cell_text(v).split():
                w = min(7.0 * len(tok), 380)
                out.append(Word(tok, x, i * 20.0, x + w, i * 20.0 + 10))
                x += w + 4
    return out
