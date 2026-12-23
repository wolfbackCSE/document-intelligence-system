"""Demo files: single invoices, a combined PDF, a ledger with seeded differences, broken files, optionally a huge PDF.
python eval/make_samples.py OUT [--big-pages 1000 [--scanned]]"""
import argparse
import io
import json
import random
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium

import make_dataset as m


def combine(parts, path):
    out = pdfium.PdfDocument.new()
    for b in parts:
        out.import_pages(pdfium.PdfDocument(b))
    out.save(str(path))


def image_pdf(imgs):
    from PIL import Image
    b = io.BytesIO()
    ims = [Image.fromarray(i) for i in imgs]
    ims[0].save(b, "PDF", save_all=True, append_images=ims[1:], resolution=150)
    return b.getvalue()


def ledger(vs, path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ledger 2026"
    ws.append(["Invoice No", "Invoice Date", "Supplier", "Customer", "Currency", "Subtotal", "Tax", "Total"])
    for v in vs:
        ws.append([v["invoice_number"], v["_d"], v["supplier_name"], v["customer_name"], v["currency"], float(v["subtotal"]), float(v["tax"]), float(v["total"])])
    wb.save(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--big-pages", type=int, default=0)
    p.add_argument("--scanned", action="store_true")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    r = random.Random(11)
    if a.big_pages:
        vs, parts, pages, labels = [], [], 0, []
        while pages < a.big_pages:
            v = m.make(r)
            v["invoice_number"] = f"BIG-{len(vs):05d}"
            data, drop = r.choice([m.dev_a, m.dev_b, m.dev_d, m.hold_e, m.hold_g])(v, r)
            if a.scanned:
                data = image_pdf([m.degrade(x, r, "scan") for x in m.rasters(data, 150)])
            pages += len(pdfium.PdfDocument(data))
            vs.append(v)
            parts.append(data)
            labels.append(m.label(v, drop))
        name = f"big_{'scanned_' if a.scanned else ''}{a.big_pages}.pdf"
        combine(parts, a.out / name)
        ledger(vs, a.out / "big_ledger.xlsx") if not a.scanned else None
        (a.out / "labels.json").write_text(json.dumps({name: {"condition": "scan" if a.scanned else "digital", "layout": "mixed", "invoices": labels}}))
        return print(name, pages, "pages", len(vs), "invoices")

    def put(name, fn, v, scan=None, fmt=None):
        data, _ = fn(v, r)
        if scan:
            m.save_scan([m.degrade(x, r, scan) for x in m.rasters(data, 170)], a.out / name, fmt)
        else:
            (a.out / name).write_bytes(data)

    v = m.make(r, 4); put("invoice_clean.pdf", m.dev_a, v)
    v = m.make(r, 3); put("invoice_scanned.png", m.dev_b, v, "scan", "png")
    v = m.make(r, 5); put("invoice_poor_photo.jpg", m.dev_a, v, "poor", "jpg")
    v = m.make(r, 45); put("invoice_multipage.tiff", m.dev_a, v, "scan", "tiff")
    v = m.make(r, 3); v["total"] = str(D(v["total"]) + 90); put("invoice_wrong_total.pdf", m.dev_a, v)
    vs = [m.make(r) for _ in range(12)]
    for i, v in enumerate(vs):
        v["invoice_number"] = f"INV-26{i:03d}"
    combine([m.dev_a(v, r)[0] for v in vs], a.out / "march_invoices.pdf")
    led = [dict(v) for v in vs]
    led[2]["total"] = str(D(led[2]["total"]) + 100)                     # wrong amount in the ledger
    led[5]["supplier_name"] = "Unrelated Vendor Ltd"
    del led[8]                                                          # invoice never booked
    led.append(dict(m.make(r), invoice_number="INV-26999"))             # booked without an invoice
    ledger(led, a.out / "march_ledger.xlsx")
    m.sheet_items([m.make(r) for _ in range(4)], a.out / "line_items.csv", r, False)
    (a.out / "broken.pdf").write_bytes((a.out / "invoice_clean.pdf").read_bytes()[:300])
    print("samples in", a.out)


if __name__ == "__main__":
    main()
