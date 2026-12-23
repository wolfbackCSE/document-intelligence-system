"""Generates labeled documents. Usage: python eval/make_dataset.py OUT --split dev|holdout --per-layout N --seed S

Split 'dev' was used while developing the rules. Split 'holdout' has different layouts, wording, date and number
formats, and was only used for scoring. Labels hold what is PRINTED: a field left off the page is null.
"""
import argparse
import csv
import io
import json
import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import cv2
import numpy as np
import openpyxl
import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.pdfgen import canvas

C = D("0.01")
A1 = "Northwind Harbor Copper Bright Summit Delta Orchid Maple Silverline Bluebird Granite Crescent Evergreen Pioneer Lotus Falcon Meridian Cedar Atlas Coral".split()
A2 = "Trading Supplies Technologies Foods Logistics Printing Textiles Engineering Medical Furniture Electronics Packaging Consulting Motors Stationers".split()
A3 = ["Ltd", "Limited", "Inc.", "LLC", "GmbH", "PLC", "Pvt Ltd", "Co."]
GOODS = ["A4 copy paper 80gsm", "Wireless mouse", "Laptop stand aluminium", "Office chair ergonomic", "HP toner cartridge 26A", "Network switch 24-port",
         "USB-C cable 2m", "Annual software license", "Consulting services", "Freight handling", "Safety helmet", "Nitrile gloves box", "Portland cement bag",
         "LED panel light 40W", "Diesel fuel", "Hotel accommodation", "Cotton fabric roll", "Steel rod 12mm", "Projector screen", "Coffee beans 1kg",
         "Machine maintenance", "Website hosting", "Training workshop", "Printed brochures", "Pallet wrap film"]
STREETS = ["Lake Road", "Station Street", "Mill Lane", "Kemal Ataturk Avenue", "King Street", "Harbour Road", "Market Square"]
CITIES = ["Dhaka 1212", "Leeds LS1 4AB", "Austin, TX 78701", "Hamburg 20095", "Chattogram 4100", "Toronto M5V 2T6"]


def company(r):
    return f"{r.choice(A1)} {r.choice(A2)} {r.choice(A3)}"


def make(r, n_items=None):
    items, sub = [], D(0)
    for _ in range(n_items or r.randint(1, 7)):
        q = D(r.choice([1, 2, 3, 5, 10, 12, 25, 40]))
        p = D(r.randint(150, 90000)) / 100
        a = (q * p).quantize(C)
        items.append({"description": r.choice(GOODS), "quantity": str(q), "unit_price": str(p.quantize(C)), "amount": str(a)})
        sub += a
    rate = r.choice([5, 7.5, 10, 15, 20])
    tax = (sub * D(str(rate)) / 100).quantize(C)
    d = date(2025, 1, 1) + timedelta(days=r.randint(0, 600))
    return {"invoice_number": r.choice(["INV-{:05d}", "{:06d}", "SI/2026/{:04d}", "A{:05d}", "INV{:06d}"]).format(r.randint(100, 9999)),
            "invoice_date": d.isoformat(), "supplier_name": company(r), "customer_name": company(r), "currency": r.choice(["USD", "EUR", "GBP", "BDT"]),
            "subtotal": str(sub), "tax": str(tax), "total": str(sub + tax), "line_items": items, "_rate": rate, "_d": d,
            "_addr": [f"{r.randint(1, 400)} {r.choice(STREETS)}, {r.choice(CITIES)}" for _ in range(2)], "_due": d + timedelta(days=30)}


SYM = {"USD": "$", "EUR": "€", "GBP": "£", "BDT": "BDT "}


def us(x):
    return f"{D(x):,.2f}"


def eu(x):
    return us(x).translate(str.maketrans(",.", ".,"))


class Doc:
    """Small helper over a reportlab canvas with top-left coordinates and automatic page breaks."""

    def __init__(self, size=A4, font="Helvetica"):
        self.buf, self.size, self.font = io.BytesIO(), size, font
        self.c = canvas.Canvas(self.buf, pagesize=size)

    def t(self, x, y, s, size=10, bold=False, right=False):
        name = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold", "Courier": "Courier-Bold"}[self.font] if bold else self.font
        self.c.setFont(name, size)
        (self.c.drawRightString if right else self.c.drawString)(x, self.size[1] - y, s)

    def line(self, y, x0=50, x1=545):
        self.c.line(x0, self.size[1] - y, x1, self.size[1] - y)

    def page(self):
        self.c.showPage()

    def bytes(self):
        self.c.save()
        return self.buf.getvalue()


def table(d, v, y, heads, xs, fmt, numbered=False, step=20, rule=True, limit=760, repeat=True):
    """heads/xs: description, qty, unit price, amount (numbers right-aligned at xs)."""
    def head(y):
        if numbered:
            d.t(50, y, "#", 9, True)
        for i, (h, x) in enumerate(zip(heads, xs)):
            d.t(x, y, h, 9, True, right=i > 0)
        if rule:
            d.line(y + 5)
        return y + step
    y = head(y)
    for i, it in enumerate(v["line_items"], 1):
        if y > limit:
            d.page()
            y = head(60) if repeat else 60
        if numbered:
            d.t(50, y, str(i), 9)
        d.t(xs[0], y, it["description"], 9)
        d.t(xs[1], y, it["quantity"], 9, right=True)
        d.t(xs[2], y, fmt(it["unit_price"]), 9, right=True)
        d.t(xs[3], y, fmt(it["amount"]), 9, right=True)
        y += step
    if y > limit - 60:
        d.page()
        y = 60
    return y + 5


# ------------------------------------------------------------------ development layouts
def dev_a(v, r):
    d, s = Doc(), SYM[v["currency"]]
    d.t(50, 60, v["supplier_name"], 16, True); d.t(50, 76, v["_addr"][0], 9); d.t(545, 60, "INVOICE", 20, True, True)
    d.t(350, 100, "Invoice No:"); d.t(545, 100, v["invoice_number"], right=True)
    d.t(350, 116, "Invoice Date:"); d.t(545, 116, v["_d"].strftime("%d %b %Y"), right=True)
    d.t(350, 132, "Due Date:"); d.t(545, 132, v["_due"].strftime("%d %b %Y"), right=True)
    d.t(50, 130, "Bill To:", bold=True); d.t(50, 146, v["customer_name"]); d.t(50, 160, v["_addr"][1], 9)
    y = table(d, v, 200, ["Description", "Qty", "Unit Price", "Amount"], [50, 350, 450, 545], us)
    for l, k in (("Subtotal", "subtotal"), (f"VAT ({v['_rate']}%)", "tax"), ("Total", "total")):
        d.t(400, y, l, bold=k == "total"); d.t(545, y, s + us(v[k]), right=True, bold=k == "total"); y += 16
    return d.bytes(), {}


def dev_b(v, r):
    d = Doc(LETTER, "Times-Roman")
    d.t(50, 50, "TAX INVOICE", 18, True)
    d.t(50, 80, "From:", bold=True); d.t(50, 95, v["supplier_name"]); d.t(50, 108, v["_addr"][0], 9)
    d.t(320, 80, "Bill To:", bold=True); d.t(320, 95, v["customer_name"]); d.t(320, 108, v["_addr"][1], 9)
    for x, h, b in ((50, "Invoice Number", v["invoice_number"]), (220, "Date", v["_d"].strftime("%B %d, %Y")), (400, "Currency", v["currency"])):
        d.t(x, 145, h, 9, True); d.t(x, 160, b)
    y = table(d, v, 195, ["Item", "Quantity", "Rate", "Line Total"], [75, 340, 440, 545], us, numbered=True)
    for l, k in (("Sub Total:", "subtotal"), ("Sales Tax:", "tax"), ("Amount Due:", "total")):
        d.t(400, y, l); d.t(545, y, us(v[k]), right=True); y += 16
    return d.bytes(), {}


def dev_c(v, r):
    """Receipt-like, sparse: no customer, sometimes no tax line."""
    d = Doc((300, 520), "Courier")
    d.t(30, 40, v["supplier_name"], 11, True); d.t(30, 54, v["_addr"][0][:38], 7)
    d.t(30, 75, "Receipt No: " + v["invoice_number"], 9); d.t(30, 88, "Date: " + v["_d"].isoformat(), 9)
    y = 112
    d.t(30, y, "Item", 8, True); d.t(180, y, "Qty", 8, True, True); d.t(222, y, "Price", 8, True, True); d.t(275, y, "Total", 8, True, True); y += 14
    for it in v["line_items"]:
        d.t(30, y, it["description"][:22], 8); d.t(180, y, it["quantity"], 8, right=True); d.t(222, y, it["unit_price"], 8, right=True); d.t(275, y, it["amount"], 8, right=True); y += 13
        it["description"] = it["description"][:22].strip()
    y += 8
    drop = {"customer_name": None}
    if r.random() < .5:
        drop.update(tax=None, subtotal=None, total=v["subtotal"])
    else:
        d.t(30, y, "Subtotal", 9); d.t(275, y, us(v["subtotal"]), 9, right=True); y += 13
        d.t(30, y, "Tax", 9); d.t(275, y, us(v["tax"]), 9, right=True); y += 13
    d.t(30, y, "TOTAL " + v["currency"], 10, True); d.t(275, y, us(drop.get("total", v["total"])), 10, True, True)
    return d.bytes(), drop


def dev_d(v, r):
    """European number format."""
    d = Doc()
    d.t(50, 55, v["supplier_name"], 14, True); d.t(50, 70, v["_addr"][0], 9)
    d.t(50, 105, "Customer: " + v["customer_name"]); d.t(50, 120, "Invoice # " + v["invoice_number"]); d.t(50, 135, "Date of issue: " + v["_d"].strftime("%d.%m.%Y"))
    d.t(50, 150, "Payment terms: 30 days")
    y = table(d, v, 185, ["Service", "Hours", "Price", "Amount"], [50, 340, 440, 545], eu)
    for l, k in (("Net amount", "subtotal"), (f"VAT {v['_rate']}%", "tax"), ("Total amount", "total")):
        d.t(380, y, l); d.t(545, y, eu(v[k]) + " " + (SYM[v["currency"]].strip()), right=True); y += 16
    return d.bytes(), {"_num_date": True}


# ------------------------------------------------------------------ holdout layouts (never used for tuning)
def hold_e(v, r):
    """Two-column key/value header, words between label and value, GST split into two lines."""
    d, s = Doc(LETTER), SYM[v["currency"]]
    d.t(560, 50, v["supplier_name"], 13, True, True); d.t(560, 64, v["_addr"][0], 8, right=True); d.t(560, 75, "Tel: +44 20 7946 0958", 8, right=True)
    d.t(50, 50, "Invoice", 24)
    d.t(50, 95, "Client", 8, True); d.t(50, 108, v["customer_name"], 11); d.t(50, 121, v["_addr"][1], 8)
    d.t(380, 95, "Invoice ID", 9); d.t(470, 95, v["invoice_number"], 9)
    d.t(380, 109, "Issue date", 9); d.t(470, 109, v["_d"].strftime("%b %d, %Y"), 9)
    d.t(380, 123, "PO Number", 9); d.t(470, 123, f"PO-{r.randint(1000, 9999)}", 9)
    y = table(d, v, 165, ["Product / Service", "Units", "Unit Cost", "Total"], [50, 360, 460, 560], us, step=24, rule=False)
    half = (D(v["tax"]) / 2).quantize(C)
    for l, x in (("Taxable amount", v["subtotal"]), (f"CGST {v['_rate'] / 2}%", half), (f"SGST {v['_rate'] / 2}%", D(v["tax"]) - half), ("Grand Total", v["total"])):
        d.t(400, y, l, 9); d.t(560, y, s + us(x), 9, right=True); y += 15
    d.t(50, y + 30, "Bank: Example Bank, Account No 00123456, Total days credit: 30", 8)
    return d.bytes(), {}


def hold_f(v, r):
    """Letter style; supplier only at the bottom under 'Issued by', totals inline, discount and shipping."""
    d = Doc(font="Times-Roman")
    disc, ship = D(r.randint(100, 900)) / 100, D(r.randint(500, 3000)) / 100
    tot = D(v["subtotal"]) - disc + ship + D(v["tax"])
    d.t(50, 60, f"Commercial Invoice No. {v['invoice_number']}", 15, True); d.t(50, 80, f"Dated {v['_d'].strftime('%d-%b-%y')}")
    d.t(50, 110, f"Sold to: {v['customer_name']}"); d.t(50, 125, f"Ship to: {v['_addr'][1]}")
    y = table(d, v, 160, ["Particulars", "Qty", "Unit price", "Net amount"], [50, 330, 430, 545], us, step=17)
    for l, x in (("Sub-total", v["subtotal"]), ("Less: Discount", -disc), ("Shipping & handling", ship), (f"Tax @ {v['_rate']}%", v["tax"]),
                 (f"Total payable ({v['currency']})", tot)):
        d.t(330, y, f"{l}"); d.t(545, y, f"({us(-x)})" if D(x) < 0 else us(x), right=True); y += 15
    d.t(50, y + 25, "Issued by: " + v["supplier_name"])
    return d.bytes(), {"total": str(tot)}


def hold_g(v, r):
    """Dense, boxed, code column, amount before quantity-like columns, tax-rate column, no tax summary half the time."""
    d, s = Doc(), v["currency"] + " "
    d.t(297, 45, v["supplier_name"], 15, True); d.t(297, 58, v["_addr"][0], 8)
    d.c.rect(45, d.size[1] - 130, 505, 55)
    d.t(50, 88, "Bill No.", 8, True); d.t(150, 88, "Bill Date", 8, True); d.t(260, 88, "Buyer", 8, True)
    d.t(50, 102, v["invoice_number"], 9); d.t(150, 102, v["_d"].strftime("%Y/%m/%d"), 9); d.t(260, 102, v["customer_name"], 9)
    y = 150
    for x, h, rt in ((50, "Code", 0), (110, "Item Description", 0), (330, "Qty", 1), (400, "Price", 1), (460, "VAT %", 1), (545, "Value", 1)):
        d.t(x, y, h, 8, True, bool(rt))
    y += 16
    for it in v["line_items"]:
        d.t(50, y, f"P{r.randint(100, 999)}", 8); d.t(110, y, it["description"], 8); d.t(330, y, it["quantity"], 8, right=True); d.t(400, y, us(it["unit_price"]), 8, right=True)
        d.t(460, y, f"{v['_rate']}%", 8, right=True); d.t(545, y, us(it["amount"]), 8, right=True); y += 14
    drop = {}
    y += 8
    rows = [("Net total", v["subtotal"]), ("Total VAT", v["tax"]), ("Invoice total", v["total"])]
    if r.random() < .5:
        rows.pop(1); drop["tax"] = None
    for l, x in rows:
        d.t(400, y, l, 9, right=True); d.t(545, y, s + us(x), 9, right=True); y += 13
    return d.bytes(), drop


def hold_h(v, r):
    """Long invoice over several pages, with 'Page x of y', right-hand labels, no number printed in 20% of cases."""
    v.update({k: x for k, x in make(r, r.randint(38, 60)).items() if k in ("line_items", "subtotal", "tax", "total", "_rate")})
    d, s, drop = Doc(), SYM[v["currency"]], {}
    rows, per = v["line_items"], 28
    pages = -(-len(rows) // per)
    for p in range(pages):
        d.t(50, 50, v["supplier_name"], 12, True); d.t(545, 50, f"Page {p + 1} of {pages}", 8, right=True)
        y = 75
        if p == 0:
            if r.random() < .2:
                drop["invoice_number"] = None
            else:
                d.t(545, 70, "Invoice Ref: " + v["invoice_number"], 10, right=True)
            d.t(545, 85, "Billing date: " + v["_d"].strftime("%d/%m/%Y"), 10, right=True); d.t(50, 85, "Invoice to", 9, True); d.t(50, 99, v["customer_name"], 10); y = 130
        for x, h, rt in ((50, "Details", 0), (340, "Qty", 1), (440, "Rate", 1), (545, "Line Value", 1)):
            d.t(x, y, h, 9, True, bool(rt))
        y += 20
        for it in rows[p * per:(p + 1) * per]:
            d.t(50, y, it["description"], 9); d.t(340, y, it["quantity"], 9, right=True); d.t(440, y, us(it["unit_price"]), 9, right=True); d.t(545, y, us(it["amount"]), 9, right=True); y += 20
        if p < pages - 1:
            d.t(545, 800, "continued on next page", 8, right=True); d.page()
    for l, k in (("Total before tax", "subtotal"), ("GST", "tax"), ("Balance due", "total")):
        d.t(440, y, l, right=True); d.t(545, y, s + us(v[k]), right=True); y += 15
    return d.bytes(), dict(drop, _num_date=True)


DEV, HOLD = [dev_a, dev_b, dev_c, dev_d], [hold_e, hold_f, hold_g, hold_h]


# ------------------------------------------------------------------ scanning simulation
def rasters(pdf_bytes, dpi):
    pdf = pdfium.PdfDocument(pdf_bytes)
    return [pdf[i].render(scale=dpi / 72, grayscale=True).to_numpy().copy() for i in range(len(pdf))]


def degrade(img, r, level):
    """level 'scan': office scanner. level 'poor': phone photo or fax quality."""
    rng = np.random.default_rng(r.randint(0, 2**31))
    poor = level == "poor"
    h, w = img.shape
    a = r.uniform(-3, 3) if poor else r.uniform(-1, 1)
    img = cv2.warpAffine(img, cv2.getRotationMatrix2D((w / 2, h / 2), a, 1), (w, h), borderValue=255)
    f = img.astype(np.float32)
    if poor:
        f = f * np.linspace(r.uniform(.6, .85), 1, w)[None, :] * .8 + 40          # uneven light, low contrast
        f = cv2.GaussianBlur(f, (0, 0), r.uniform(.7, 1.2))
    else:
        f = cv2.GaussianBlur(f, (0, 0), .5)
    f += rng.normal(0, 14 if poor else 5, f.shape)
    img = np.clip(f, 0, 255).astype(np.uint8)
    return cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 45 if poor else 80])[1], 0)


def save_scan(imgs, path, fmt):
    ims = [Image.fromarray(i) for i in imgs]
    if fmt == "png":
        ims[0].save(path)
    elif fmt == "jpg":
        ims[0].save(path, quality=80)
    else:                                                   # multi-page tiff or image-only pdf
        ims[0].save(path, save_all=True, append_images=ims[1:], **({"compression": "tiff_lzw"} if fmt == "tiff" else {"resolution": 150}))


# ------------------------------------------------------------------ spreadsheets
def sheet_register(vs, path, r, hold):
    heads = (["Inv No", "Bill Date", "Vendor", "Client", "CCY", "Net Amount", "VAT Amount", "Gross Amount"] if hold else
             ["Invoice Number", "Invoice Date", "Supplier", "Customer", "Currency", "Subtotal", "Tax", "Total"])
    keys = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]
    rows = [heads] + [[(date.fromisoformat(v[k]) if k == "invoice_date" and path.suffix == ".xlsx" else float(v[k]) if k in ("subtotal", "tax", "total") and path.suffix == ".xlsx" else v[k])
                       for k in keys] for v in vs]
    if hold:
        rows = [["Accounts payable register"], []] + rows + [["Total", "", "", "", "", "", "", ""]]
    write(rows, path, ";" if hold else ",")
    for v in vs:
        v["line_items"] = []


def sheet_items(vs, path, r, hold):
    heads = (["Invoice", "Date", "Vendor Name", "Client Name", "Currency Code", "Product", "Units", "Unit Cost", "Line Amount", "Net", "GST", "Grand Total"] if hold else
             ["Invoice No", "Invoice Date", "Supplier Name", "Customer Name", "Currency", "Description", "Qty", "Unit Price", "Line Total", "Subtotal", "Tax", "Invoice Total"])
    rows = [heads]
    for v in vs:
        for i, it in enumerate(v["line_items"]):
            head = [v["invoice_number"], v["invoice_date"], v["supplier_name"], v["customer_name"], v["currency"]]
            rows.append((head if i == 0 or not hold else [""] * 5) + [it["description"], it["quantity"], it["unit_price"], it["amount"]] +
                        ([v["subtotal"], v["tax"], v["total"]] if i == 0 or not hold else [""] * 3))
    write(rows, path, "\t" if hold else ",")


def sheet_form(vs, path, r, hold):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for i, v in enumerate(vs):
        ws = wb.create_sheet(f"Inv{i + 1}")
        lab = (["Vendor", "Client", "Bill No", "Bill date", "Currency"] if hold else ["Supplier:", "Bill To:", "Invoice No:", "Invoice Date:", "Currency:"])
        ws.append(["INVOICE"]); ws.append([])
        for l, k in zip(lab, ["supplier_name", "customer_name", "invoice_number", "invoice_date", "currency"]):
            ws.append([l, date.fromisoformat(v[k]) if k == "invoice_date" else v[k]])
        ws.append([]); ws.append(["Particulars", "Units", "Rate", "Amount"] if hold else ["Description", "Qty", "Unit Price", "Amount"])
        for it in v["line_items"]:
            ws.append([it["description"], float(it["quantity"]), float(it["unit_price"]), float(it["amount"])])
        ws.append([])
        for l, k in zip(["Net total", "VAT", "Grand total"] if hold else ["Subtotal", "Tax", "Total"], ["subtotal", "tax", "total"]):
            ws.append([None, None, l, float(v[k])])
    wb.save(path)


def write(rows, path, delim):
    if path.suffix == ".xlsx":
        wb = openpyxl.Workbook()
        for row in rows:
            wb.active.append(row)
        wb.save(path)
    else:
        with open(path, "w", newline="", encoding="cp1252" if delim == ";" else "utf-8") as f:
            csv.writer(f, delimiter=delim).writerows(rows)


def label(v, drop):
    out = {k: x for k, x in v.items() if not k.startswith("_")}
    out.update({k: x for k, x in drop.items() if not k.startswith("_")})
    return out


def build(out, split, per, seed):
    out.mkdir(parents=True, exist_ok=True)
    r, labels = random.Random(seed), {}
    layouts, hold = (HOLD, True) if split == "holdout" else (DEV, False)
    for fn in layouts:
        for i in range(per):
            for cond in ("digital", "scan", "poor"):
                v = make(r)
                data, drop = fn(v, r)
                name = f"{fn.__name__}_{i:02d}_{cond}"
                if cond == "digital":
                    path = out / f"{name}.pdf"
                    path.write_bytes(data)
                else:
                    small = fn is dev_c                      # receipts are small paper scanned at higher resolution
                    imgs = [degrade(x, r, cond) for x in rasters(data, (250 if small else 170) if cond == "scan" else (200 if small else 140))]
                    fmt = r.choice(["pdf", "tiff"] + (["png", "jpg"] if len(imgs) == 1 else []))
                    path = out / f"{name}.{fmt}"
                    save_scan(imgs, path, fmt)
                labels[path.name] = {"condition": cond, "layout": fn.__name__, "invoices": [label(v, drop)]}
    for i in range(max(2, per // 2)):
        for kind, fn in (("register", sheet_register), ("items", sheet_items), ("form", sheet_form)):
            for ext in ([".xlsx"] if kind == "form" else [".xlsx", ".csv"]):
                vs = [make(r) for _ in range(3 if kind == "form" else 12)]
                for n, v in enumerate(vs):
                    v["invoice_number"] = f"{'BL' if hold else 'INV'}-{i}{n:02d}{r.randint(100, 999)}"
                path = out / f"{split}_sheet_{kind}_{i:02d}{ext}"
                fn(vs, path, r, hold)
                labels[path.name] = {"condition": "spreadsheet", "layout": f"sheet_{kind}", "invoices": [label(v, {}) for v in vs]}
    (out / "labels.json").write_text(json.dumps(labels, indent=1, ensure_ascii=False))
    print(f"{len(labels)} files, {sum(len(x['invoices']) for x in labels.values())} invoices in {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--split", choices=["dev", "holdout"], default="dev")
    p.add_argument("--per-layout", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    build(a.out, a.split, a.per_layout, a.seed)
