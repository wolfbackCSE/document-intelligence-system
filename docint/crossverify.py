"""Compare the invoices of two processed documents: PDF against PDF, or PDF against Excel/CSV."""
from decimal import Decimal
from difflib import SequenceMatcher

from . import db
from .normalize import name_key, parse_number

COMPARE = ("invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")
MONEY = {"subtotal", "tax", "total"}


def _load(doc_id):
    recs = db.rows("SELECT * FROM records WHERE document_id=? ORDER BY id", (doc_id,))
    items = {}
    for r in db.rows("SELECT l.* FROM line_items l JOIN records r ON r.id=l.record_id WHERE r.document_id=? ORDER BY l.record_id, l.position", (doc_id,)):
        items.setdefault(r["record_id"], []).append(r)
    return recs, items


def _same(field, a, b, tol):
    if field in MONEY:
        return abs(parse_number(a) - parse_number(b)) <= tol
    if field.endswith("_name"):
        x, y = name_key(a) or "", name_key(b) or ""
        return x == y or SequenceMatcher(None, x, y).ratio() >= .88
    return a == b


def _items(a, b, tol):
    """Pairs lines by amount first, then by description, and reports what is left."""
    left, diffs = list(b), []
    for x in a:
        ax = parse_number(x["amount"])
        def score(y):
            ay = parse_number(y["amount"])
            s = SequenceMatcher(None, (x["description"] or "").lower(), (y["description"] or "").lower()).ratio()
            return s + (1 if ax is not None and ay is not None and abs(ax - ay) <= tol else 0)
        y = max(left, key=score, default=None)
        if y is None or score(y) < .6:
            diffs.append({"line": x["position"], "problem": "missing_right", "left": x["description"], "right": None})
            continue
        left.remove(y)
        for k in ("quantity", "unit_price", "amount"):
            p, q = parse_number(x[k]), parse_number(y[k])
            if p is not None and q is not None and abs(p - q) > (tol if k != "quantity" else 0):
                diffs.append({"line": x["position"], "problem": k, "left": x[k], "right": y[k], "description": x["description"]})
    diffs += [{"line": y["position"], "problem": "missing_left", "left": None, "right": y["description"]} for y in left]
    return diffs


def cross_verify(left_id, right_id, tolerance="0.01"):
    tol = Decimal(str(tolerance))
    (la, li), (ra, ri) = _load(left_id), _load(right_id)
    by_key = {}
    for r in ra:
        if r["invoice_key"]:
            by_key.setdefault(r["invoice_key"], []).append(r)
    used, results = set(), []
    brief = lambda r: r and {"record_id": r["id"], "invoice_number": r["invoice_number"], "supplier_name": r["supplier_name"],
                             "total": r["total"], "currency": r["currency"], "page": r["page_from"]}
    for a in la:
        options = [r for r in by_key.get(a["invoice_key"], []) if r["id"] not in used] if a["invoice_key"] else []
        # same number from several suppliers: prefer the matching supplier, then the matching total
        b = max(options, key=lambda r: ((r["supplier_key"] == a["supplier_key"]), r["total"] == a["total"]), default=None)
        if b is None:
            results.append({"status": "missing_right", "left": brief(a), "right": None, "differences": [], "not_compared": []})
            continue
        used.add(b["id"])
        diffs, skipped = [], []
        for f in COMPARE:
            if a[f] is None or b[f] is None:
                if (a[f] is None) != (b[f] is None):
                    skipped.append(f)                        # present on one side only: reported, not called a match
            elif not _same(f, a[f], b[f], tol):
                diffs.append({"field": f, "left": a[f], "right": b[f]})
        lines = _items(li[a["id"]], ri[b["id"]], tol) if li.get(a["id"]) and ri.get(b["id"]) else []
        results.append({"status": "mismatch" if diffs or lines else "match", "left": brief(a), "right": brief(b),
                        "differences": diffs, "line_differences": lines, "not_compared": skipped})
    results += [{"status": "missing_left", "left": None, "right": brief(r), "differences": [], "not_compared": []} for r in ra if r["id"] not in used]
    summary = {s: sum(r["status"] == s for r in results) for s in ("match", "mismatch", "missing_left", "missing_right")}
    order = {"mismatch": 0, "missing_right": 1, "missing_left": 2, "match": 3}
    results.sort(key=lambda r: order[r["status"]])
    return {"summary": summary, "results": results}
