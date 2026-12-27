"""Document processing, OCR, multi-page handling and damaged files."""
import io

import cv2
import numpy as np
import pypdfium2 as pdfium
import pytest
from conftest import assert_matches, values
from PIL import Image

import make_dataset as m
from docint import db, jobs, reader, worker
from docint.config import settings


def scan(data, r, level="scan", dpi=170):
    return [m.degrade(x, r, level) for x in m.rasters(data, dpi)]


def enc(img, fmt):
    b = io.BytesIO()
    Image.fromarray(img).save(b, fmt)
    return b.getvalue()


@pytest.mark.parametrize("layout", m.DEV + m.HOLD[:1], ids=lambda f: f.__name__)
def test_digital_pdf(app, inv, rnd, layout):
    data, drop = layout(inv, rnd)
    gold = m.label(inv, drop)
    d = app.add("a.pdf", data)
    (rec,) = app.records(d["id"])
    assert_matches(rec, gold)
    assert db.one("SELECT method FROM pages")["method"] == "text"


@pytest.mark.parametrize("fmt,name", [("PNG", "a.png"), ("JPEG", "a.jpg"), ("TIFF", "a.tiff")])
def test_scanned_image_ocr(app, inv, rnd, fmt, name):
    inv["invoice_number"] = "INV-04321"
    d = app.add(name, enc(scan(m.dev_a(inv, rnd)[0], rnd)[0], fmt))
    (rec,) = app.records(d["id"])
    assert_matches(rec, inv)
    p = db.one("SELECT * FROM pages")
    assert p["method"] == "ocr" and p["ocr_conf"] > .85


def test_image_only_pdf_goes_through_ocr(app, inv, rnd):
    inv["invoice_number"] = "INV-04321"
    b = io.BytesIO()
    Image.fromarray(scan(m.dev_a(inv, rnd)[0], rnd)[0]).save(b, "PDF", resolution=170)
    d = app.add("scan.pdf", b.getvalue())
    assert db.one("SELECT method FROM pages")["method"] == "ocr"
    assert values(app.records(d["id"])[0])["total"] == inv["total"]


def test_sideways_and_uneven_light(inv, rnd):
    img = scan(m.dev_a(inv, rnd)[0], rnd, "poor", 170)[0]
    words, conf = reader.ocr_image(cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE))
    assert conf > .75 and any("INVOICE" in w.text for w in words)


def test_multi_page_invoice_and_multi_invoice_pdf(app, rnd):
    long = m.make(rnd, 70)
    d = app.add("long.pdf", m.dev_a(long, rnd)[0])
    recs = app.records(d["id"])
    assert d["page_count"] >= 3 and len(recs) == 1
    assert_matches(recs[0], long)

    vs = [m.make(rnd, 2) for _ in range(25)]
    for i, v in enumerate(vs):
        v["invoice_number"] = f"MM-{i:03d}"
    out = pdfium.PdfDocument.new()
    for v in vs:
        out.import_pages(pdfium.PdfDocument(m.dev_b(v, rnd)[0]))
    b = io.BytesIO()
    out.save(b)
    d = app.add("many.pdf", b.getvalue())
    recs = app.records(d["id"])
    assert [values(r)["invoice_number"] for r in recs] == [v["invoice_number"] for v in vs]
    assert all(r["status"] == "valid" for r in recs)


def test_multi_frame_tiff(app, rnd):
    v = m.make(rnd, 40)
    ims = [Image.fromarray(i) for i in scan(m.dev_a(v, rnd)[0], rnd)]
    b = io.BytesIO()
    ims[0].save(b, "TIFF", save_all=True, append_images=ims[1:])
    d = app.add("a.tif", b.getvalue())
    assert d["page_count"] == len(ims) > 1 and d["pages_done"] == len(ims) and len(app.records(d["id"])) == 1


def test_truncated_and_encrypted_files_fail_without_retry(app, inv, rnd):
    pdf = m.dev_a(inv, rnd)[0]
    d = app.add("cut.pdf", pdf[:300])
    assert (d["status"], d["error_code"]) == ("failed", "corrupted")
    d = app.add("cut.png", enc(np.full((900, 700), 255, np.uint8), "PNG")[:200])
    assert d["status"] == "failed"
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(PdfReader(io.BytesIO(pdf)))
    w.encrypt("secret", algorithm="RC4-128")
    b = io.BytesIO()
    w.write(b)
    d = app.add("locked.pdf", b.getvalue())
    assert d["error_code"] == "encrypted" and "password" in d["error"]
    assert db.one("SELECT MAX(attempts) n FROM jobs")["n"] == 1


@pytest.mark.parametrize("name,data,code", [("a.pdf", b"hello", "content_mismatch"), ("a.png", b"%PDF-1.4", "content_mismatch"), ("a.exe", b"MZ", "unsupported_type"),
                                            ("a.pdf", b"", "empty_file"), ("noext", b"x", "unsupported_type")])
def test_wrong_files_are_refused_at_upload(app, name, data, code):
    r = app.upload(name, data)
    assert not r["accepted"] and r["error"]["code"] == code


def test_one_unreadable_page_does_not_lose_the_document(app, rnd, monkeypatch):
    v = m.make(rnd, 70)
    real = reader.read_pdf_page
    monkeypatch.setattr(reader, "read_pdf_page", lambda pdf, i: 1 / 0 if i == 1 else real(pdf, i))
    d = app.add("a.pdf", m.dev_a(v, rnd)[0])
    assert d["status"] == "needs_review" and d["pages_failed"] == 1
    assert values(app.records(d["id"])[0])["invoice_number"] == v["invoice_number"]


def test_transient_error_is_retried_then_fails(app, inv, rnd, monkeypatch):
    from docint import pipeline
    monkeypatch.setattr(pipeline, "finalize", lambda j, d: 1 / 0)
    monkeypatch.setattr(jobs.time, "time", iter(float(i * 1000) for i in range(10**6)).__next__)
    r = app.upload("a.pdf", m.dev_a(inv, rnd)[0])
    app.run()
    j = db.one("SELECT * FROM jobs WHERE kind='finalize'")
    assert j["attempts"] == settings.max_attempts and app.doc(r["id"])["error_code"] == "processing_error"


def test_job_of_a_dead_worker_is_taken_over(app, inv, rnd):
    r = app.upload("a.pdf", m.dev_a(inv, rnd)[0])
    old = jobs.claim("dead")
    assert jobs.claim("other") is None                         # leased
    jobs.release("dead")
    app.run()
    assert app.doc(r["id"])["status"] == "completed"
    with db.tx() as c:
        assert not jobs.owns(c, old)                           # a late result of the dead worker is ignored


def test_non_invoice_is_reported_and_searchable(app):
    from docint import search
    d = m.Doc()
    d.t(50, 100, "Minutes of the annual gardening club meeting held in the village hall")
    doc = app.add("minutes.pdf", d.bytes())
    assert doc["error_code"] == "no_invoice_found" and not app.records(doc["id"])
    assert search.search("gardening", "keyword")[0]["filename"] == "minutes.pdf"


def test_split_ocr_invoice_number_is_uncertain():
    from docint.extract_rules import find_number
    from docint.layout import Word, to_lines
    line = lambda conf: to_lines([Word(t, x, 0, x + 40, 10, conf) for t, x in (("Invoice", 0), ("No:", 45), ("INV-0005", 90), ("1", 134))])
    assert find_number(line(.95))["confidence"] <= .5


@pytest.mark.parametrize("bill,ship", [("BILL TO", "SHIP T0"), ("BILL T0", "SHIP T0"), ("Bill To", "Ship To")])
def test_label_misread_as_t0_is_not_a_customer(bill, ship):
    """Found on a real invoice: the customer was reported as 'SHIP T0'."""
    from docint.extract_rules import extract
    from docint.layout import Word, to_lines
    rows = [(0, bill, 0), (0, ship, 300), (0, "INVOICE DATE", 600), (0, "11/02/2019", 800), (20, "John Smith", 0), (20, "John Smith", 300), (20, "DUE DATE", 600), (20, "26/02/2019", 800)]
    ws = []
    for y, text, x in rows:
        for t in text.split():
            ws.append(Word(t, x, y, x + 8 * len(t), y + 10, .95))
            x += 8 * len(t) + 5
    f = extract(to_lines(ws))["fields"]
    assert f["customer_name"]["value"] == "John Smith"
    assert f["invoice_date"]["value"] == "2019-02-11" and not f["invoice_date"]["ambiguous"]


def test_month_first_is_learned_from_the_due_date():
    from docint.extract_rules import find_date
    from docint.layout import Word, to_lines
    ws = [Word("Date:", 0, 0, 40, 10), Word("03/04/2026", 45, 0, 110, 10), Word("Due", 0, 20, 25, 30), Word("04/25/2026", 45, 20, 110, 30)]
    assert find_date(to_lines(ws))["value"] == "2026-03-04"


def till(text):
    """Receipt text as OCR lines: two spaces or more start a new cell."""
    from docint.layout import Word, to_lines
    ws = []
    for i, row in enumerate(text.strip("\n").splitlines()):
        x = 0
        for part in __import__("re").split(r"(\s+)", row):
            if part.strip():
                ws.append(Word(part, x, i * 20, x + 8 * len(part), i * 20 + 10, .93))
            x += 8 * len(part)
    return to_lines(ws)


def test_till_receipt():
    """Shapes seen on real till receipts: a note above the letterhead, RM amounts, tender lines, a zero total."""
    from docint.extract_rules import extract
    f = extract(till("""
lee wei han
GREEN LEAF STATIONERY SDN. BHD.
No.5, Jalan Mawar 7, Taman Contoh
Cashier A   Receipt No : CS00012345
Date: 25/12/2018
TOTAL RM   9.00
CASH   10.00
CHANGE   1.00
GST SUMMARY
TOTAL   0.00
"""))["fields"]
    got = {k: v and v["value"] for k, v in f.items()}
    assert got["supplier_name"] == "GREEN LEAF STATIONERY SDN. BHD."
    assert (got["invoice_number"], got["invoice_date"], got["total"], got["currency"]) == ("CS00012345", "2018-12-25", "9.00", "MYR")


def test_address_is_never_the_supplier():
    from docint.extract_rules import find_letterhead
    assert find_letterhead(till("No.1, Jalan Mawar 10/5, Bandar Baru"), None) is None


def test_tender_lines_never_create_a_total():
    from docint.extract_rules import extract
    assert extract(till("Date: 25/12/2018\nCASH   10.00\nCHANGE   1.00"))["fields"]["total"] is None


def test_net_total_is_the_subtotal_not_the_total():
    from docint.extract_rules import extract
    f = extract(till("Net total   100.00\nVAT   15.00\nGrand total   115.00"))["fields"]
    assert (f["subtotal"]["value"], f["total"]["value"]) == ("100.00", "115.00")


def fields_of(text):
    from docint.extract_rules import extract
    return {k: v and v["value"] for k, v in extract(till(text))["fields"].items()}


def test_unlabelled_date_is_offered_but_needs_review():
    from docint.extract_rules import find_date
    d = find_date(till("Some Shop Sdn Bhd\nORD #60 -REG #2- 24/06/2018 22:43:04"))
    assert d["value"] == "2018-06-24" and d["confidence"] < .6
    assert find_date(till("24/06/2018\n25/06/2018")) is None          # two dates: no guess
    assert find_date(till("Due 24/06/2018")) is None


def test_total_confirmed_by_cash_and_change():
    assert fields_of("Total Rounded   7.25\nEat-In Total   7.35\nCash Tendered   20.00\nChange   12.65")["total"] == "7.35"
    assert fields_of("Net Amt :   36.00\nReceived   36.00\nChange :   0.00")["total"] == "36.00"
    assert fields_of("Total Paid   20 20\nrand Total   14,20\nTotal (Incl GST, 0%)   14.18\nChange   6 00")["total"] == "14.20"


def test_total_of_the_tax_table_is_ignored():
    assert fields_of("TOTAL   11.60\nGST SUMMARY\nTotal :   10.94   0.66")["total"] == "11.60"


def test_registration_numbers():
    f = fields_of("MOONLIGHT CAKE HOUSE SDN BHD 862725-U\nGST <D NO: 001872379904\nNo.3, Jalan $821/39")
    assert f["supplier_name"] == "MOONLIGHT CAKE HOUSE SDN BHD" and f["tax"] is None and f["currency"] is None
