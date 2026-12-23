"""Business rules. Values are never changed here; problems are reported as issues."""
from datetime import date, timedelta
from decimal import Decimal

from .config import settings
from .normalize import parse_number

REQUIRED = {"invoice_number": "error", "invoice_date": "error", "supplier_name": "error", "total": "error",
            "customer_name": "warning", "currency": "warning", "subtotal": "warning", "tax": "warning"}
NAMES = {f: f.replace("_", " ") for f in REQUIRED}
CENT = Decimal("0.01")


def _d(v):
    return parse_number(v)


def validate(rec, notes=(), today=None):
    """rec: {"fields": {name: {"value","confidence",...}|None}, "line_items": [...], "record_type"} -> list of issues."""
    out = []
    add = lambda code, sev, field, msg: out.append({"code": code, "severity": sev, "field": field, "message": msg})
    f = rec["fields"]
    v = {k: (x["value"] if x else None) for k, x in f.items()}
    register = rec.get("record_type") == "register_row"
    for code, field, msg in notes:
        add(code, "warning", field, msg)

    # missing and uncertain
    no_tax_ok = (v.get("tax") is None and v.get("subtotal") and v.get("total") and
                 _d(v["subtotal"]) - (_d(v.get("discount")) or 0) + (_d(v.get("shipping")) or 0) == _d(v["total"]))
    for k, sev in REQUIRED.items():
        if v.get(k) is None:
            if k == "tax" and no_tax_ok:
                sev = "info"                                 # total equals subtotal: simply untaxed
            if register and k in ("customer_name", "subtotal", "tax"):
                sev = "info"
            add("missing_field", sev, k, f"No {NAMES[k]} was found.")
        else:
            x = f[k]
            if x.get("ambiguous") and k == "invoice_date":
                add("ambiguous_date", "warning", k, f"Day and month could be swapped; read as {v[k]} from \"{x.get('evidence', '')[:60]}\".")
            elif x.get("ambiguous") and k == "currency":
                add("inferred_currency", "info", k, f"{v[k]} is inferred from the symbol \"{x.get('evidence')}\", which other currencies share.")
            elif x.get("confidence", 1) < settings.review_confidence:
                add("low_confidence", "warning", k, f"Low confidence ({x['confidence']:.0%}) in {NAMES[k]}.")
    if not rec["line_items"] and not register:
        add("missing_line_items", "warning", "line_items", "No line items were found.")

    # values
    if v.get("invoice_date"):
        d = date.fromisoformat(v["invoice_date"])
        if d > (today or date.today()) + timedelta(days=1):
            add("future_date", "warning", "invoice_date", f"The invoice date {d} is in the future.")
    sub, tax, tot = _d(v.get("subtotal")), _d(v.get("tax")), _d(v.get("total"))
    disc, ship = _d(v.get("discount")) or Decimal(0), _d(v.get("shipping")) or Decimal(0)
    for k, n in (("subtotal", sub), ("tax", tax), ("total", tot)):
        if n is not None and n < 0:
            add("negative_amount", "warning", k, f"The {k} is negative ({n}); a credit note?")
    if tax is not None and sub and tax > sub * Decimal("0.5"):
        add("implausible_tax", "warning", "tax", f"Tax {tax} is more than half of the subtotal {sub}.")

    # line arithmetic
    amounts = []
    for i, it in enumerate(rec["line_items"], 1):
        q, p, a = _d(it.get("quantity")), _d(it.get("unit_price")), _d(it.get("amount"))
        if a is None:
            add("line_missing_amount", "warning", "line_items", f"Line {i} has no readable amount.")
        amounts.append(a)
        if a is not None and (q is None) != (p is None):
            add("line_incomplete", "warning", "line_items", f"Line {i} has no readable {'quantity' if q is None else 'unit price'}.")
        if None not in (q, p, a):
            tol = max(CENT, abs(q) * Decimal("0.005"))      # unit prices are printed rounded
            if abs(q * p - a) > tol:
                add("line_math", "error", "line_items", f"Line {i}: {q} x {p} = {(q * p).quantize(CENT)}, but the amount is {a}.")
        if it.get("confidence", 1) < 0.4:
            add("low_confidence", "warning", "line_items", f"Line {i}: the numbers were hard to read.")

    tol = Decimal("0.02")
    if amounts and None not in amounts:
        s = sum(amounts)
        t2 = tol + CENT * len(amounts) / 2
        ref = sub if sub is not None else tot
        if ref is not None:
            tax_incl = tot is not None and abs(s + ship - disc - tot) <= t2
            if sub is not None and abs(s - sub) > t2 and abs(s - disc - sub) > t2 and not tax_incl:
                add("items_vs_subtotal", "error", "subtotal", f"Line items add up to {s}, but the subtotal is {sub}.")
            elif sub is None and not tax_incl and (tax is None or abs(s + tax + ship - disc - tot) > t2):
                add("items_vs_total", "error", "total", f"Line items add up to {s}, which does not lead to the total {tot}.")
    if sub is not None and tot is not None:
        t = tax or Decimal(0)
        options = {sub + t - disc + ship, sub + t + ship}     # second: the subtotal is already net of the discount
        if all(abs(o - tot) > tol for o in options):
            shown = sub + t - disc + ship
            add("total_mismatch", "error", "total", f"Subtotal {sub} + tax {t}" + (f" - discount {disc}" if disc else "") +
                (f" + shipping {ship}" if ship else "") + f" = {shown}, but the total is {tot}.")
    return out


def status_for(issues):
    return "needs_review" if any(i["severity"] in ("error", "warning") for i in issues) else "valid"
