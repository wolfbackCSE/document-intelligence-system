from datetime import date

import make_dataset as m
from conftest import values
from docint.crossverify import cross_verify
from docint.validate import status_for, validate


def rec(items=(("2", "50.00", "100.00"),), **kw):
    f = dict(invoice_number="A1", invoice_date="2026-01-02", supplier_name="S", customer_name="C", currency="USD", subtotal="100.00", tax="10.00", total="110.00", discount=None, shipping=None)
    f.update(kw)
    return {"fields": {k: v and {"value": v, "confidence": .95} for k, v in f.items()}, "record_type": "invoice",
            "line_items": [{"description": "x", "quantity": q, "unit_price": p, "amount": a} for q, p, a in items]}


def codes(r, **kw):
    return {i["code"] for i in validate(r, today=date(2026, 6, 1), **kw)}


def test_consistent_invoice_passes():
    assert codes(rec()) == set()
    assert codes(rec(discount="10.00", shipping="5.00", total="105.00")) == set()
    assert status_for(validate(rec(tax=None, total="100.00"))) == "valid"      # untaxed, and it adds up


def test_problems_are_found():
    assert "total_mismatch" in codes(rec(total="120.00"))
    assert "items_vs_subtotal" in codes(rec(subtotal="80.00", total="90.00"))
    assert "line_math" in codes(rec(items=[("3", "50.00", "100.00")]))
    assert "line_incomplete" in codes(rec(items=[(None, "50.00", "100.00")]))
    assert "future_date" in codes(rec(invoice_date="2027-01-01"))
    assert "negative_amount" in codes(rec(total="-110.00"))
    assert "missing_field" in codes(rec(invoice_number=None))
    assert "missing_line_items" in codes(rec(items=()))
    r = rec()
    r["fields"]["total"]["confidence"] = .3
    assert "low_confidence" in codes(r)


def test_duplicates_are_linked_and_released(app, inv, rnd):
    a = app.add("a.pdf", m.dev_a(inv, rnd)[0])
    again = app.upload("copy.pdf", m.dev_a(inv, rnd)[0] + b"\n%x")
    app.run()
    for d in (a["id"], again["id"]):
        assert "duplicate_invoice" in [i["code"] for i in app.records(d)[0]["issues"]]
    other = dict(inv, supplier_name="Another Company Ltd")                     # same number, other supplier: allowed
    b = app.add("b.pdf", m.dev_a(other, rnd)[0])
    assert app.records(b["id"])[0]["status"] == "valid"


def test_identical_file_is_not_stored_twice(app, inv, rnd):
    data = m.dev_a(inv, rnd)[0]
    first = app.add("a.pdf", data)
    r = app.upload("b.pdf", data)
    assert not r["accepted"] and r["duplicate_of"] == first["id"]


def test_cross_verification_pdf_with_excel_and_pdf(app, rnd, tmp_path):
    import make_samples as s
    vs = [m.make(rnd) for _ in range(6)]
    for i, v in enumerate(vs):
        v["invoice_number"] = f"INV-7{i:03d}"
    s.combine([m.dev_a(v, rnd)[0] for v in vs], tmp_path / "a.pdf")
    led = [dict(v) for v in vs]
    led[1]["total"] = "1.00"
    led.pop(4)
    s.ledger(led, tmp_path / "l.xlsx")
    changed = [dict(v, line_items=[dict(i) for i in v["line_items"]]) for v in vs]
    changed[0]["line_items"][0]["quantity"] = "999"
    s.combine([m.dev_b(v, rnd)[0] for v in changed], tmp_path / "b.pdf")
    a, l, b = (app.add(n, (tmp_path / n).read_bytes())["id"] for n in ("a.pdf", "l.xlsx", "b.pdf"))
    x = cross_verify(a, l)
    assert x["summary"] == {"match": 4, "mismatch": 1, "missing_left": 0, "missing_right": 1}
    assert x["results"][0]["differences"] == [{"field": "total", "left": vs[1]["total"], "right": "1.00"}]
    y = cross_verify(a, b)
    assert y["summary"]["mismatch"] == 1 and y["results"][0]["line_differences"][0]["problem"] == "quantity"
    # a PDF and its ledger row are not duplicates of each other
    assert not any(i["code"] == "duplicate_invoice" for r in app.records(l) for i in r["issues"])
