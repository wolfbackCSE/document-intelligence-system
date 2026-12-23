import io
import random
from pathlib import Path

import openpyxl
import pytest
from conftest import assert_matches, values

import make_dataset as m
from docint import db


def build(fn, tmp_path, name, hold, n=4):
    r = random.Random(3)
    vs = [m.make(r) for _ in range(n)]
    for i, v in enumerate(vs):
        v["invoice_number"] = f"S-{i:03d}"
    fn(vs, tmp_path / name, r, hold)
    return vs, (tmp_path / name).read_bytes()


@pytest.mark.parametrize("hold", [False, True])
@pytest.mark.parametrize("fn,name", [(m.sheet_register, "r.xlsx"), (m.sheet_register, "r.csv"), (m.sheet_items, "i.xlsx"), (m.sheet_items, "i.csv"), (m.sheet_form, "f.xlsx")])
def test_layouts(app, tmp_path, fn, name, hold):
    vs, data = build(fn, tmp_path, name, hold)
    recs = app.records(app.add(name, data)["id"])
    assert len(recs) == len(vs)
    for rec, v in zip(recs, vs):
        assert_matches(rec, v)


def test_legacy_xls_with_two_sheets(app):
    d = app.add("old.xls", (Path(__file__).parent / "fixtures" / "legacy.xls").read_bytes())
    a, b = app.records(d["id"])
    assert d["page_count"] == 2 and values(a)["invoice_date"] == "2026-03-04" and a["status"] == "valid"
    assert "total_mismatch" in [i["code"] for i in b["issues"]]


def test_bad_cells_become_null_with_a_reason(app):
    d = app.add("a.csv", "Invoice No,Date,Supplier,Total\nA-1,soon,Alpha Ltd,12x4\n".encode())
    (r,) = app.records(d["id"])
    v = values(r)
    assert v["total"] is None and v["invoice_date"] is None
    assert {(i["code"], i["field"]) for i in r["issues"]} >= {("unreadable_value", "total"), ("unreadable_value", "invoice_date")}


def test_damaged_workbooks(app):
    assert app.add("a.xlsx", b"PK\x03\x04" + b"0" * 500)["error_code"] == "corrupted"
    assert app.add("a.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 500)["error_code"] == "corrupted"
    b = io.BytesIO()
    openpyxl.Workbook().save(b)
    assert app.add("empty.xlsx", b.getvalue())["error_code"] == "empty_file"


def test_encodings_and_delimiters(app):
    d = app.add("a.csv", "Invoice No;Date;Supplier;Total\nA-1;2026-01-02;Müller GmbH;1.234,50\n".encode("cp1252"))
    v = values(app.records(d["id"])[0])
    assert v["supplier_name"] == "Müller GmbH" and v["total"] == "1234.50"
    assert db.one("SELECT COUNT(*) n FROM pages")["n"] == 1
