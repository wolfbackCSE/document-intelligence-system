"""Reading and writing invoice records."""
import json
import time

from . import db
from .extract_rules import FIELDS
from .normalize import invoice_key, name_key, parse_number
from .validate import status_for, validate


def save_record(conn, document_id, rec, pages):
    v = {k: (x["value"] if x else None) for k, x in rec["fields"].items()}
    meta = {k: {a: b for a, b in x.items() if a != "value"} for k, x in rec["fields"].items() if x}
    meta["_notes"] = [list(n) for n in rec.get("notes", [])]
    meta["_items"] = [{"confidence": it.get("confidence"), "page": it.get("page")} for it in rec["line_items"]]
    tot = parse_number(v["total"])
    cur = conn.execute(
        "INSERT INTO records(document_id, record_type, page_from, page_to, invoice_number, invoice_key, invoice_date, supplier_name, supplier_key,"
        " customer_name, currency, subtotal, tax, discount, shipping, total, total_num, meta, status, updated_at) VALUES (%s)" % ",".join("?" * 20),
        (document_id, rec["record_type"], pages[0], pages[-1], v["invoice_number"], invoice_key(v["invoice_number"]), v["invoice_date"],
         v["supplier_name"], name_key(v["supplier_name"]), v["customer_name"], v["currency"], v["subtotal"], v["tax"], v["discount"],
         v["shipping"], v["total"], float(tot) if tot is not None else None, json.dumps(meta, ensure_ascii=False), "needs_review", time.time()))
    rid = cur.lastrowid
    save_items(conn, rid, rec["line_items"])
    return rid


def save_items(conn, rid, items):
    conn.execute("DELETE FROM line_items WHERE record_id=?", (rid,))
    conn.executemany("INSERT INTO line_items VALUES (?,?,?,?,?,?)",
                     [(rid, i, it.get("description"), it.get("quantity"), it.get("unit_price"), it.get("amount")) for i, it in enumerate(items, 1)])


def load_record(rid):
    r = db.one("SELECT r.*, d.filename, d.kind FROM records r JOIN documents d ON d.id=r.document_id WHERE r.id=?", (rid,))
    if not r:
        return None
    meta = json.loads(r.pop("meta"))
    items = db.rows("SELECT description, quantity, unit_price, amount FROM line_items WHERE record_id=? ORDER BY position", (rid,))
    for it, m in zip(items, meta.get("_items", [])):
        it.update(m)
    fields = {k: ({"value": r[k], **meta.get(k, {})} if r[k] is not None else None) for k in FIELDS}
    for k in (*FIELDS, "invoice_key", "supplier_key", "total_num"):
        r.pop(k, None)
    r.update(fields=fields, line_items=items, notes=meta.get("_notes", []),
             issues=db.rows("SELECT code, severity, field, message FROM validation_issues WHERE record_id=? ORDER BY id", (rid,)))
    return r


def revalidate(conn, rid, approved=False):
    """Recomputes issues, including duplicates against every other document."""
    rec = load_record(rid)
    issues = validate(rec, [tuple(n) for n in rec["notes"]])
    row = conn.execute("SELECT invoice_key, supplier_key, record_type, total FROM records WHERE id=?", (rid,)).fetchone()
    if row["invoice_key"]:
        # A PDF and the ledger row describing it are not duplicates, so only equal record types are compared.
        for o in conn.execute(
                "SELECT r.id, r.total, r.supplier_key, d.filename, r.page_from FROM records r JOIN documents d ON d.id=r.document_id "
                "WHERE r.invoice_key=? AND r.record_type=? AND r.id<>? ORDER BY r.id LIMIT 20", (row["invoice_key"], row["record_type"], rid)).fetchall():
            same = o["supplier_key"] == row["supplier_key"]
            if not same and o["supplier_key"] and row["supplier_key"]:
                continue                                   # different suppliers may reuse numbers
            diff = "" if o["total"] == row["total"] else f" with a different total ({o['total']})"
            issues.append({"code": "duplicate_invoice", "severity": "error" if same else "warning", "field": "invoice_number",
                           "message": f"The same invoice number{' and supplier' if same else ''} appears in {o['filename']}, page {o['page_from']} (record {o['id']}){diff}."})
    conn.execute("DELETE FROM validation_issues WHERE record_id=?", (rid,))
    conn.executemany("INSERT INTO validation_issues(record_id, code, severity, field, message) VALUES (?,?,?,?,?)",
                     [(rid, i["code"], i["severity"], i["field"], i["message"]) for i in issues])
    status = "approved" if approved else status_for(issues)
    conn.execute("UPDATE records SET status=? WHERE id=?", (status, rid))
    return status


def siblings(conn, key, exclude=()):
    """Unapproved records sharing an invoice key; their duplicate flags depend on each other."""
    if not key:
        return []
    return [r[0] for r in conn.execute("SELECT id FROM records WHERE invoice_key=? AND status<>'approved' LIMIT 200", (key,)) if r[0] not in exclude]


def refresh_document_status(conn, document_id):
    n = conn.execute("SELECT COUNT(*) n, SUM(status='needs_review') r FROM records WHERE document_id=?", (document_id,)).fetchone()
    d = conn.execute("SELECT status, pages_failed FROM documents WHERE id=?", (document_id,)).fetchone()
    if d["status"] in ("completed", "needs_review"):
        st = "needs_review" if n["r"] or not n["n"] or d["pages_failed"] else "completed"
        conn.execute("UPDATE documents SET status=? WHERE id=?", (st, document_id))


def record_text(rec):
    """What gets indexed for one invoice."""
    f = {k: x["value"] for k, x in rec["fields"].items() if x}
    parts = [f"Invoice {f.get('invoice_number', '')} {f.get('invoice_date', '')}", f"Supplier {f.get('supplier_name', '')}",
             f"Customer {f.get('customer_name', '')}", f"Total {f.get('currency', '')} {f.get('total', '')}"]
    parts += [it["description"] for it in rec["line_items"][:200] if it.get("description")]
    return "\n".join(parts)
