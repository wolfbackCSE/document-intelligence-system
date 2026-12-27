"""Layout-aware invoice extraction. Deterministic, offline, and every value carries its evidence.

A value is only ever returned if it was printed in the document next to a recognised label, or (supplier only)
as the letterhead. Nothing is computed: a missing subtotal stays null and validation reports it.
"""
import re
from difflib import SequenceMatcher

from .config import settings
from .layout import Cell
from .normalize import CURRENCY_CODES, NUM_RE, find_currency, invoice_key, money, parse_date, parse_number, qty

FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency",
          "subtotal", "tax", "discount", "shipping", "total")

L = lambda p: re.compile(p, re.I)
NO = r"(?:no|nos|num|number|nr|id|1d|ld|ref|reference|#|№)\b\.?|#|№"
LABELS = {
    "invoice_number": [
        (L(rf"^(?:tax\s+|sales\s+|commercial\s+)?(?:invoice|inv|bill|receipt|facture|rechnung)\s*[.\-]?\s*(?:{NO})\s*[:.#]*"), .97),
        (L(rf"^(?:document|doc|reference|ref|voucher|serial)\s*[.\-]?\s*(?:{NO})?\s*[:.#]+"), .75),
        (L(r"^(?:tax\s+)?(?:invoice|receipt|bill)\s*[:#]\s*"), .9),
        (L(rf"^(?:cash\s+)?(?:bill|slip|trans(?:action)?|trx|trn)\s*[.\-]?\s*(?:{NO})\s*[:.#]*"), .8),
        (L(r"^.{1,45}?\b(?:invoice|receipt|bill|inv|document|doc)\s*\.?\s*(?:no|number|#)\s*[:.#]+\s*"), .75),   # label further along a till line
        (L(r"^(?:tax\s+)?(?:invoice|receipt)\s+(?=[A-Z]{0,5}[-/]?\d)"), .8),
    ],
    "invoice_date": [
        (L(r"^(?:invoice|inv|bill|billing|receipt|tax)\s*\.?\s*(?:date|dated|dt)\s*[:.]*"), .97),
        (L(r"^(?:date\s+of\s+(?:issue|invoice)|date\s+issued|issue\s+date|issued(?:\s+on)?|dated)\s*[:.]*"), .95),
        (L(r"^date\s*[:.]*(?!\s*(?:due|of\s+supply))"), .88),
    ],
    "supplier_name": [
        (L(r"^(?:supplier|vendor|seller|sold\s+by|issued\s+by|bill(?:ed)?\s+from|supplied\s+by|from|merchant|payee)(?:\s+(?:name|details))?\s*(?::|$)"), .95),
    ],
    "customer_name": [
        (L(r"^(?:bill(?:ed)?\s*to|invoice(?:d)?\s*to|sold\s*to|customer|client|buyer|purchaser|charge\s+to)(?:\s+(?:name|details))?\s*(?:[:.]|$|(?=\s[A-Z]))"), .95),
        (L(r"^(?:to|attention|attn|m/s)\s*(?::|$)"), .7),
    ],
    "subtotal": [
        (L(r"^(?:sub\s*[-.]?\s*total|total\s+(?:before|excl\w*\.?|excluding|without)\s*(?:of\s+)?(?:tax|vat|gst)?|"
           r"net\s+(?:amount|total|value)|taxable\s+(?:amount|value)|amount\s+(?:before|excl\w*\.?)\s+(?:tax|vat|gst)|"
           r"(?:goods|items?|merchandise)\s+total|net\s*(?=:|$))"), .95),
    ],
    "tax": [
        (L(r"^(?:total\s+(?:tax|vat|gst)\b|(?:sales\s+|output\s+|state\s+|local\s+|add(?:ed)?:?\s+)?(?:tax|vat|gst|hst|pst|cgst|sgst|igst|mwst|tva|iva)\b)"
           r"(?!\s*(?:id|no|number|reg|invoice|inv|date|code|identification|incl|payer|point|rate\s*$|#))(?:\s+(?:amount|total))?"), .95),
    ],
    "discount": [(L(r"^(?:less:?\s+)?(?:trade\s+|total\s+|special\s+)?(?:discount|rebate)\b"), .95)],
    "shipping": [(L(r"^(?:shipping|freight|delivery|postage|carriage|handling|s&h)(?:\s*(?:&|and)\s*\w+)?(?:\s+(?:charges?|cost|fee|amount))?\s*(?=[:$\d(€£₹৳]|$)"), .9)],
    "total": [
        (L(r"^(?:grand\s*total|total\s+(?:amount\s+)?(?:due|payable)|(?:invoice|bill)\s+(?:total|amount)|amount\s+(?:due|payable)|net\s+payable|"
           r"total\s+(?:incl\w*\.?|including)(?:\s+(?:of\s+)?(?:tax|vat|gst))?)"), .97),
        (L(r"^(?:total\s+amount\b|(?:total\s+rounded|rounded\s+total|nett\s+total|total\s+after\s+rounding|total\s+sales?)\b)"), .93),
        (L(r"^(?:total|totals|gesamt|gesamtbetrag)(?!\s*(?:items?|qty|quantity|pages?|tax|vat|gst|discount|hours|units|weight|savings?|saved|paid|before|excl\w*|without|net))\b"), .9),
        (L(r"^balance(?:\s+(?:due|payable))?\b"), .8),
    ],
}
MONEY_FIELDS = ("subtotal", "tax", "discount", "shipping", "total")
OTHER_LABEL = L(r"^(?:due\s*date|payment|terms|ship(?:ped)?\s*to|deliver(?:y|ed)?\s*(?:to|date|address)|p\.?\s*o\.?\b|purchase\s+order|order|page|phone|tel|fax|"
                r"e-?mail|web|www|address|account|acct|bank|iban|swift|sort\s+code|(?:vat|gst|tax|tin|bin|ein|abn|company)\s*(?:id|no|number|reg)|"
                r"notes?|thank|currency|project|contract|salesperson|due|sku|item|qty|description|period|cashier|table|register)\b")
TITLE = L(r"^(?:tax\s+|sales\s+|commercial\s+|proforma\s+|pro\s*forma\s+|original\s+|cash\s+)?(?:invoice|bill|receipt|facture|rechnung|statement|original|copy|duplicate)\s*[.:]?$")
ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-/_.]*$", re.I)
PAGE_OF = L(r"\bpage\s*:?\s*(\d+)\s*(?:of|/)\s*(\d+)")

COLUMNS = {
    "description": "description,item description,item,product,service,services,particulars,details,product service,product description,goods,article,item name,description of goods,product name,work description,activity",
    "quantity": "qty,quantity,hours,hrs,units,qnty,pcs,quantity shipped,no of units,menge",
    "unit_price": "unit price,price,rate,unit cost,unit rate,price each,cost,hourly rate,price per unit,unit,each",
    "amount": "amount,total,line total,total price,net amount,line amount,ext price,extended price,value,sum,total amount,extension,extended,line value,net value,net price",
    "_ignore": "sku,code,item code,no,sl,sl no,s no,sr no,sr,line,ref,part no,part number,uom,tax,vat,gst,tax rate,vat rate,tax %,vat %,discount,disc,disc %,hsn,hsn sac,date,item no,product code,item #,#,pos",
}
COL = {name: key for key, names in COLUMNS.items() for name in names.split(",")}


def is_label(text):
    text = re.sub(r"\b([Tt])0\b", r"\1o", text)              # OCR reads 'SHIP TO' as 'SHIP T0'
    return bool(OTHER_LABEL.match(text) or TITLE.match(text) or any(rx.match(text) for rs in LABELS.values() for rx, _ in rs))


def val(value, conf, line=None, evidence="", **kw):
    return {"value": value, "confidence": round(max(0.0, min(conf, 1.0)), 2), "page": line.page if line else None,
            "evidence": evidence[:160], "source": "rules", **kw}


# ---------------------------------------------------------------- generic label -> value lookup
def _sub(cell, start_char):
    """The part of a cell after `start_char`, keeping the word boxes."""
    pos, keep = 0, []
    for w in cell.words:
        if pos >= start_char - 1 and pos + len(w.text) > start_char:
            keep.append(w)
        pos += len(w.text) + 1
    return Cell(keep) if keep else None


def _below(lines, i, cell, depth=2, tol=3.0):
    """Cells under `cell` in the next lines, aligned with its left edge or overlapping it."""
    seen = 0
    for ln in lines[i + 1:i + 1 + depth + 2]:
        if ln.page != lines[i].page or ln.y - lines[i].y > (depth + 1.2) * 2.2 * lines[i].h:
            return
        hit = [c for c in ln.cells if abs(c.x0 - cell.x0) <= tol * ln.h or (c.x0 < cell.x1 and c.x1 > cell.x0)]
        if hit:
            yield ln, min(hit, key=lambda c: abs(c.x0 - cell.x0))
            seen += 1
            if seen >= depth:
                return


def candidates(lines, field):
    """Yields (label_conf, line, cell_with_value, position) for each label occurrence."""
    for i, ln in enumerate(lines):
        for j, cell in enumerate(ln.cells):
            for rx, conf in LABELS[field]:
                m = rx.match(cell.text)
                if not m:
                    continue
                rest = _sub(cell, m.end())
                if rest and rest.text.strip(" :#.-"):
                    yield conf, ln, rest, "inline"
                elif j + 1 < len(ln.cells) and not is_label(ln.cells[j + 1].text):
                    yield conf, ln, ln.cells[j + 1], "right"
                for ln2, c2 in _below(lines, i, cell):
                    if is_label(c2.text):
                        break
                    yield conf - .05, ln2, c2, "below"
                break


# ---------------------------------------------------------------- header fields
def find_number(lines):
    out = []
    for conf, ln, cell, pos in candidates(lines, "invoice_number"):
        toks = cell.text.strip(" :#.").split()
        if not toks or (pos == "below" and len(toks) > 2):   # an address line, not a number
            continue
        tok = toks[0].strip(".,:;#")
        if len(toks) > 1 and tok.isalpha() and tok.isupper() and len(tok) <= 5 and re.match(r"^[-/]?\d", toks[1]):
            tok = f"{tok} {toks[1]}" if toks[1][0].isdigit() else tok + toks[1]   # 'INV 1023'
        if not re.search(r"\d", tok) or not ID_RE.match(tok.replace(" ", "")) or len(tok) < 2 or (len(tok) == 2 and not tok.isdigit()):
            continue
        if parse_date(tok, settings.day_first)[0] and re.search(r"[-/.].*[-/.]", tok) and len(tok) <= 10 and not tok[0].isalpha():
            continue
        c = conf * (.5 + .5 * cell.words[0].conf)
        if cell.words[0].conf < 1 and re.search(r"[OoIl]\d|\d[OoIl]|[A-Za-z][01](?!\d)", tok):
            c = min(c, .55)                                  # OCR cannot tell O/0 and I/1 apart here: ask a person
        if cell.words[0].conf < 1 and len(toks) > 1 and tok[-1].isdigit() and re.fullmatch(r"\d+", toks[1]):
            c = min(c, .5)                                   # 'INV-0005 1': OCR may have split the number
        out.append(val(tok, c, ln, ln.text))
    return max(out, key=lambda v: v["confidence"], default=None)


def day_order(lines):
    """True (day first), False (month first) or None, judged from the unambiguous numeric dates on the same
    document: a due date of 26/02/2019 shows how 11/02/2019 must be read."""
    seen = set()
    for m in re.finditer(r"(?<![\d/.-])(\d{1,2})([-/.])(\d{1,2})\2(?:\d{4}|\d{2})(?![\d/.-])", "\n".join(l.text for l in lines)):
        a, b = int(m[1]), int(m[3])
        if 12 < a <= 31 and 1 <= b <= 12:
            seen.add(True)
        elif 12 < b <= 31 and 1 <= a <= 12:
            seen.add(False)
    return seen.pop() if len(seen) == 1 else None


def find_date(lines):
    out, order = [], day_order(lines)
    for conf, ln, cell, pos in candidates(lines, "invoice_date"):
        iso, amb = parse_date(cell.text, settings.day_first if order is None else order)
        amb = amb and order is None
        if iso:
            out.append(val(iso, conf * (.5 + .5 * cell.conf) - (.25 if amb else 0), ln, ln.text, ambiguous=amb))
    return max(out, key=lambda v: v["confidence"], default=None) or lone_date(lines, order)


NOT_ISSUE = L(r"\b(?:due|deliver\w*|expir\w*|valid|ship\w*|order|period|best\s+before|return)\b")


def lone_date(lines, order):
    """Tills often print the date without a label. If the document has exactly one date, it is offered with a
    confidence below the review threshold, so a person always confirms it."""
    found = {}
    for ln in lines:
        if not NOT_ISSUE.search(ln.text):
            iso, amb = parse_date(ln.text, settings.day_first if order is None else order)
            if iso:
                found.setdefault(iso, (ln, amb and order is None))
    if len(found) != 1:
        return None
    iso, (ln, amb) = found.popitem()
    return val(iso, .55, ln, ln.text, ambiguous=amb, method="only_date_on_document")


NAME_STOP = L(r"\s+(?:invoice|date|due|phone|tel|e-?mail|vat|gst|tax|address|page)\b.*$|\s{2,}.*$")


def plausible_name(s):
    letters = sum(ch.isalpha() for ch in s)
    return (not parse_date(s + " 2000")[0] and letters >= 3 and letters >= .5 * len(s.replace(" ", "")) and "@" not in s and len(s) <= 90
            and not re.search(r"www\.|https?:|\.com\b", s, re.I) and not is_label(s))


def tidy_name(s):
    s = re.sub(r"\s*\(?\b\d{5,12}\s?-\s?[A-Z]\)?\s*$", "", s)    # company registration number: '862725-U'
    s = NAME_STOP.sub("", s).strip(" :;,|-_*'\"‘’“”")
    return re.sub(r"^(?:m/s\.?|messrs\.?)\s+", "", s, flags=re.I)


ADDRESS = L(r"^\d+[\s,]|\b(?:street|st\.|road|rd\.?|avenue|ave|suite|floor|lane|drive|blvd|p\.?o\.? box|house|zip|jalan|jln|taman|lorong|lot|persiaran|kampung)\b|^no\.?\s*\d|\b\d{4,6}\b|^\(?\+?\d")


def find_name(lines, field):
    out = []
    for conf, ln, cell, pos in candidates(lines, field):
        name = tidy_name(cell.text)
        if plausible_name(name) and not ADDRESS.search(name):
            out.append(val(name, conf * (.5 + .5 * cell.conf), ln, ln.text))
    if not out:
        return None
    top = max(v["confidence"] for v in out)
    return next(v for v in out if v["confidence"] >= top - .02)




LEGAL = L(r"\b(?:sdn|bhd|ltd|limited|inc|llc|gmbh|corp|plc|pvt|llp)\b")


def find_letterhead(lines, customer):
    """No 'From:' label: the supplier is the first name-like text at the top of page one."""
    first = [ln for ln in lines if ln.page == lines[0].page][:9]
    hs = sorted(ln.h for ln in lines)
    body = hs[len(hs) // 2] if hs else 1
    best = None
    for rank, ln in enumerate(first):
        if any(rx.match(c.text) for c in ln.cells for rx, _ in LABELS["customer_name"]):
            break
        for c in ln.cells:
            name = tidy_name(re.sub(r"\s+(?:tax\s+)?(?:invoice|receipt)$", "", c.text, flags=re.I))
            if not plausible_name(name) or (ADDRESS.search(name) and not LEGAL.search(name)) or (customer and name == customer["value"]):
                continue
            if any(rx.match(c.text) for rs in LABELS.values() for rx, _ in rs) or re.search(r":\s*\S", c.text):
                continue
            if c.conf < 1 and not re.search(r"[A-Za-z]{4}", name):
                continue                                     # handwriting and logos come out of OCR as short fragments
            size = max(w.y1 - w.y0 for w in c.words) / body
            score = .72 - .04 * rank + min(.12, .1 * max(0, size - 1))
            # A legal suffix settles it. A lower-case line is more likely a cashier or a note than a printed letterhead.
            score += .22 if re.search(r"\b(sdn|bhd|s/b|enterprise|trading)\b", name, re.I) else -.25 if name == name.lower() else 0
            score += .08 if re.search(r"\b(ltd|limited|inc|llc|gmbh|corp|co|plc|pvt|company|llp|srl|bv|ag)\b\.?", name, re.I) else 0
            v = val(name, min(score, .85) * (.5 + .5 * c.conf), ln, ln.text, method="letterhead")
            if best is None or v["confidence"] > best["confidence"]:
                best = v
    return best


# ---------------------------------------------------------------- money
def numbers_in(text):
    """Amounts in a text, without percentages. A number touching letters, or following a letter/digit mix such as
    'T4 167.10', is a misread fragment of a longer number and is ignored rather than returned truncated."""
    text = re.sub(r"\(?\s*@?\s*\d+(?:[.,]\d+)?\s*%\s*\)?", " ", text)
    text = re.sub(r"(?<=\d)\s?([.,])\s?(?=\d{2,3}(?:\D|$))", r"\1", text)
    text = re.sub(r"(?<![\d.,])(\d{1,3}) (?=\d{3},\d{2}(?!\d))", r"\1", text)      # 37 424,56
    text = re.sub(r"(?:US|AU|A|CA|C|HK|S|NZ)?\$|[€£₹৳₩฿₫₺¥]|\b(?:%s|Tk\.?|Rs\.?|RM)(?=\s*\d)" % "|".join(CURRENCY_CODES), " ", text)
    out = []
    for m in NUM_RE.finditer(text):
        s = m.group()
        before, after = text[:m.end() - len(s.lstrip())], text[m.end():]
        s = s.strip()
        if after.startswith("/") or before.endswith("/"):
            continue                                         # part of a date, an address or an id
        if re.match(r"[A-Za-z]", after) or re.search(r"[A-Za-z]$", before) or re.search(r"(?:[A-Za-z]+\d|\d+[A-Za-z])[A-Za-z\d]*[.,]?\s$", before) \
                or re.search(r"[A-Za-z§][.,]$", before) or (re.search(r"\d[.,]\d{3}\s$", before) and re.fullmatch(r"\d\d", s)):
            continue
        if s.startswith("(") != s.endswith(")"):
            s = s.strip("()")
        if re.fullmatch(r"0\d{5,}|\d{9,}", s):
            continue                                         # a registration number, not an amount
        n = parse_number(s)
        if n is not None:
            out.append((n, bool(re.search(r"[.,]\d{2}\)?-?$", s))))
    return out


TENDER = L(r"^\W*(?:total\s+paid|paid\s*by|paid|cash|tendered|received|amount\s+(?:paid|received|tendered)|change)\b")
TAX_TABLE = L(r"^\W*(?:(?:gst|tax|vat|sst)\s+(?:summary|analysis|code)|_?tax\s*code)\b")


def cash_minus_change(lines):
    """What was paid according to the tender lines. Only used to choose between printed totals, never as a value."""
    got = {}
    for ln in lines:
        m = TENDER.match(ln.text)
        # '20 20' for 20.20 is safe to accept here, because the result only selects among printed totals
        nums = numbers_in(re.sub(r"(?<=\d) (?=\d\d\W*$)", ".", ln.text)) if m else []
        if nums:
            got["change" if re.match(r"\W*change", ln.text, re.I) else "cash"] = abs(nums[-1][0])
    return got["cash"] - got["change"] if len(got) == 2 else None


def total_from_tender(lines):
    """A total that is printed on or next to a total line and equals cash minus change: two independent readings."""
    due = cash_minus_change(lines)
    if not due or due <= 0:
        return None
    word = L(r"\b(?:total|nett?\s+am(?:oun)?t|amount\s+due)\b")
    for i, ln in enumerate(lines):
        near = word.search(ln.text) or (i and re.fullmatch(r"\W*(?:grand\s+)?total\W*", lines[i - 1].text, re.I))
        if near and not TENDER.match(ln.text) and not TAX_TABLE.match(ln.text) and any(n == due for n, _ in numbers_in(ln.text)):
            return val(money(due), .9 * (.4 + .6 * min(w.conf for w in ln.words if any(ch.isdigit() for ch in w.text))), ln, ln.text, method="matches_cash_minus_change")
    return None


def find_money(lines, field, start=0):
    out = []
    for i in range(start, len(lines)):
        ln = lines[i]
        for j, cell in enumerate(ln.cells):
            hit = next(((m, c) for rx, c in LABELS[field] if (m := rx.match(cell.text))), None)
            if not hit:
                continue
            m, conf = hit
            tail_cells = []
            for c in ln.cells[j + 1:]:
                if is_label(c.text) and not numbers_in(c.text[:3]):
                    break
                tail_cells.append(c)
            tail = cell.text[m.end():] + "  " + "  ".join(c.text for c in tail_cells)
            nums = numbers_in(tail)
            wconf = min([w.conf for c in (tail_cells[-1:] or [cell]) for w in c.words])
            src = ln
            if not nums and not re.search(r"[A-Za-z]{4,}", tail):
                for ln2, c2 in _below(lines, i, cell, depth=1, tol=2):
                    nums, wconf, src, conf = numbers_in(c2.text), c2.conf, ln2, conf - .1
            if nums:
                n, cents = nums[-1]
                if field == "discount":
                    n = abs(n)
                out.append((n, val(money(n), (conf - (0 if cents else .12)) * (.4 + .6 * wconf), src, ln.text), i))
            break
    if not out:
        return None
    if field == "tax":
        rows, seen = [], set()
        for n, v, i in out:
            if (n, v["evidence"]) not in seen:
                seen.add((n, v["evidence"]))
                rows.append((n, v, i))
        summary = [r for r in rows if re.search(r"total\s+(?:tax|vat|gst)", r[1]["evidence"], re.I)]
        rows = summary[-1:] or rows
        if len(rows) > 1:                                   # CGST + SGST, or two VAT rates
            v = dict(rows[0][1], value=money(sum(r[0] for r in rows)), evidence=" + ".join(r[1]["evidence"] for r in rows)[:160],
                     method="sum_of_printed_tax_lines")
            v["confidence"] = min(r[1]["confidence"] for r in rows)
            return v
        return rows[0][1]
    if field == "total" and len({n for n, _, _ in out}) > 1:
        table = next((i for i, ln in enumerate(lines) if TAX_TABLE.match(ln.text)), len(lines))
        out = [r for r in out if r[0] != 0 and r[2] < table] or [r for r in out if r[0] != 0] or out   # not the tax table's own total
    top = max(v["confidence"] for _, v, _ in out)
    return [v for _, v, _ in out if v["confidence"] >= top - .03][-1]


# ---------------------------------------------------------------- line items
def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#% ]", " ", s.lower())).strip()


def _col(phrase):
    if phrase in COL:
        return COL[phrase]
    if len(phrase) >= 5:
        for name, key in COL.items():
            if abs(len(name) - len(phrase)) <= 1 and len(name) >= 5 and SequenceMatcher(None, name, phrase).ratio() >= .85:
                return key
    return None


def header_columns(line):
    """[(key, x0, x1)] if the line is a line-item table header."""
    ws = [w for w in line.words if _norm(w.text)]
    cols, i, matched = [], 0, 0
    while i < len(ws):
        for n in (4, 3, 2, 1):
            grp = ws[i:i + n]
            if len(grp) < n or any(b.x0 - a.x1 > 1.6 * line.h for a, b in zip(grp, grp[1:])):
                continue
            key = _col(re.sub(r" (usd|eur|gbp|bdt|inr|tk|rs)$", "", _norm(" ".join(w.text for w in grp))))
            if key:
                cols.append((key, grp[0].x0, grp[-1].x1))
                matched += n
                i += n
                break
        else:
            i += 1
    keys = [c[0] for c in cols]
    if "description" not in keys and {"quantity", "unit_price", "amount"} <= set(keys) and ws[0].conf < 1:
        first = min((c for c in cols if c[0] != "_ignore"), key=lambda c: c[1])
        if ws[0].x1 < first[1]:                              # OCR garbled 'Item': its position is enough
            cols.insert(0, ("description", ws[0].x0, ws[0].x1))
            matched += 1
            keys.append("description")
    if "description" not in keys or matched < .6 * len(ws):
        return None
    # duplicates: 'Item | Description' -> the later one is the text; 'Unit | Unit price' likewise
    final = {}
    for idx, (k, a, b) in enumerate(cols):
        if k == "_ignore":
            final[f"_{idx}"] = (a, b)
        elif k in final:
            if k in ("description", "unit_price"):
                final[f"_{idx}"] = final[k]
                final[k] = (a, b)
            else:
                final[f"_{idx}"] = (a, b)
        else:
            final[k] = (a, b)
    if "amount" not in final and not {"quantity", "unit_price"} <= final.keys():
        return None
    return final if len(cols) >= 2 else None


def _is_num(t):
    return parse_number(t) is not None


def assign(line, cols):
    """Words -> columns. The description owns everything between its header and the next column."""
    order = sorted(cols.items(), key=lambda kv: kv[1][0])
    names = [k for k, _ in order]
    d = names.index("description")
    d0 = cols["description"][0]
    dend = order[d + 1][1][0] if d + 1 < len(order) else 1e9
    out = {k: [] for k in cols}
    for cell in line.cells:
        groups = [cell.words]
        numeric_tail = len(cell.words) > 1 and any(cell.x0 < b and cell.x1 > a for k, (a, b) in cols.items() if k != "description")
        if numeric_tail:
            groups = [[w] for w in cell.words]
        for g in groups:
            x0, x1, text = g[0].x0, g[-1].x1, " ".join(w.text for w in g)
            def dist(k):
                a, b = cols[k]
                if k == "description":
                    b = max(b, dend - 2.5 * line.h) if d + 1 < len(order) else 1e9
                return max(a - x1, x0 - b, 0) + .001 * abs((a + b) / 2 - (x0 + x1) / 2)
            if _is_num(text) or re.fullmatch(r"[$€£₹৳¥]|[A-Z]{3}|\d+(\.\d+)?%", text):
                k = min(cols, key=dist)
            elif d0 - 2 * line.h <= x0 < dend:
                k = "description"
            else:
                k = min(cols, key=dist)
            out[k] += g
    return out


def _joined_num(words):
    if not words:
        return None
    n = parse_number(" ".join(w.text for w in words))
    if n is None:
        vals = [v for w in words if (v := parse_number(w.text)) is not None]
        n = vals[0] if len(vals) == 1 else None
    return n


STOP = [rx for f in ("subtotal", "tax", "total", "discount", "shipping") for rx, _ in LABELS[f]]
SKIP = L(r"^(?:page\s+\d|continued|carried\s+forward|brought\s+forward|c/f|b/f)")


def find_items(lines):
    """Returns (items, index of the first line after the table)."""
    items, cols, end, gap_y, page = [], None, 0, None, None
    pending = None
    for i, ln in enumerate(lines):
        h = header_columns(ln)
        if h:
            cols, end, gap_y, page, pending = h, i + 1, ln.y, ln.page, None
            continue
        if cols is None or SKIP.match(ln.text):
            continue
        if ln.page != page:                                  # table may continue without a repeated header
            page, gap_y = ln.page, None
        a = assign(ln, cols)
        q, p, amt = (_joined_num(a.get(k)) for k in ("quantity", "unit_price", "amount"))
        stop = any(rx.match(c.text) for c in ln.cells[:3] for rx in STOP)
        if stop and not (q is not None and p is not None):
            cols, end = None, i
            continue
        desc = " ".join(w.text for w in a["description"]).strip(" |")
        numeric = amt is not None or (q is not None and p is not None)
        if numeric and (desc or q is not None):
            if amt is None and "amount" in cols and a.get("amount"):
                pass                                         # printed but unreadable: stays null, validation flags it
            words = [w for k in ("quantity", "unit_price", "amount") for w in a.get(k, [])]
            it = {"description": desc or pending or None, "quantity": qty(q), "unit_price": money(p), "amount": money(amt),
                  "confidence": round(min([w.conf for w in words] or [0]), 2), "page": ln.page}
            pending = None
            items.append(it)
            gap_y, end = ln.y, i + 1
        elif desc and not (q or p) and len(ln.cells) <= 2 and any(ch.isalpha() for ch in desc):
            close = gap_y is not None and ln.y - gap_y < 2.0 * ln.h
            if items and close and items[-1]["page"] == ln.page:
                items[-1]["description"] = f"{items[-1]['description'] or ''} {desc}".strip()
                gap_y = ln.y
            elif not items or gap_y is None:
                pending = desc
    return items, end


# ---------------------------------------------------------------- OCR label repair
CANON = [c.split() for c in ("Invoice No,Invoice Number,Invoice Date,Bill To,Billed To,Sold To,Invoice To,Due Date,Amount Due,Balance Due,Total Due,Sub Total,"
                             "Subtotal,Sales Tax,Grand Total,Total Amount,Net Amount,Net Total,Unit Price,Quantity,Description,Line Total,Customer,Supplier,"
                             "Currency,Discount,Shipping,Date of issue,Receipt No,Bill No,Bill Date,Taxable amount,Total payable,Invoice Total").split(",")]


def repair_labels(lines):
    """'Bilt To' -> 'Bill To'. Only labels read by OCR are touched, never values."""
    for ln in lines:
        for cell in ln.cells:
            if cell.conf >= 1:
                continue
            for a, b in zip(cell.words, cell.words[1:]):
                if b.text.rstrip(":").upper() == "T0" and a.text.lower() in ("bill", "billed", "ship", "shipped", "sold", "invoice", "invoiced", "deliver"):
                    b.text = b.text.replace("0", "O" if b.text[0] == "T" and a.text.isupper() else "o")
            cell.text = " ".join(w.text for w in cell.words)
            if is_label(cell.text):
                continue
            for i in range(len(cell.words)):
                if i and _norm(cell.words[i - 1].text) in COL:
                    continue
                best = None
                for canon in CANON:
                    grp = cell.words[i:i + len(canon)]
                    a, b = "".join(re.sub(r"[^a-z]", "", w.text.lower()) for w in grp), "".join(canon).lower()
                    if len(grp) == len(canon) and len(b) >= 6 and abs(len(a) - len(b)) <= 1 and a != b:
                        r = SequenceMatcher(None, a, b).ratio()
                        if r >= .8 and (best is None or r > best[0]):
                            best = (r, canon, grp)
                if best:
                    for w, t in zip(best[2], best[1]):
                        w.text = t + (":" if w.text.endswith(":") else "")
                    cell.text = " ".join(w.text for w in cell.words)
                break                                        # only the start of a cell can be a label
    return lines


def suspicion(lines):
    """How many arithmetic or completeness problems a reading has. Used to choose between OCR passes, so the
    document's own redundancy (quantity x price = amount, lines = subtotal) picks the better reading."""
    items, _ = find_items(lines)
    bad = 0
    nums = lambda it: [parse_number(it[k]) for k in ("quantity", "unit_price", "amount")]
    for it in items:
        q, p, a = nums(it)
        bad += None in (q, p, a) or abs(q * p - a) > max(1, abs(q)) * parse_number("0.01")
    sub, tot, tax = (find_money(lines, k) for k in ("subtotal", "total", "tax"))
    if items and all(it["amount"] for it in items) and sub:
        bad += abs(sum(parse_number(it["amount"]) for it in items) - parse_number(sub["value"])) > parse_number("0.05")
    if sub and tot and tax:
        bad += abs(parse_number(sub["value"]) + parse_number(tax["value"]) - parse_number(tot["value"])) > parse_number("0.02")
    has_header = any(header_columns(l) for l in lines)
    return bad + (has_header and not items) + (bool(items) and not tot and not sub)


# ---------------------------------------------------------------- one invoice
def extract(lines):
    """lines of one invoice (one or more pages) -> {"fields": {...}, "line_items": [...]}"""
    f = dict.fromkeys(FIELDS)
    if not lines:
        return {"fields": f, "line_items": []}
    repair_labels(lines)
    items, end = find_items(lines)
    f["invoice_number"] = find_number(lines)
    f["invoice_date"] = find_date(lines)
    f["customer_name"] = find_name(lines, "customer_name")
    f["supplier_name"] = find_name(lines, "supplier_name") or find_letterhead(lines, f["customer_name"])
    for k in MONEY_FIELDS:
        f[k] = find_money(lines, k, end if items else 0) or (find_money(lines, k) if items and k == "total" else None)
    paid = total_from_tender(lines)
    if paid and (f["total"] is None or f["total"]["value"] != paid["value"]):
        f["total"] = paid
    # currency: labelled first, then the whole document
    text = "\n".join(l.text for l in lines)
    m = re.search(r"\bcurrency\s*[:\-]?\s*([A-Z]{3})\b", text, re.I)
    code, certain, ev = find_currency(m.group(1).upper()) if m else (None, False, None)
    if not code:
        code, certain, ev = find_currency(text)
    if code:
        f["currency"] = val(code, .95 if certain else .65, lines[0], ev or "", ambiguous=not certain)
        f["currency"]["page"] = None
    return {"fields": f, "line_items": items}


# ---------------------------------------------------------------- splitting multi-invoice files
def segment(pages):
    """pages: [(page_no, lines)] -> [[page_no, ...], ...]. A new invoice starts when the number changes, at a
    'page 1 of n', or at a fresh invoice title once the current invoice already has its total."""
    groups, cur, cur_key, closed = [], [], None, False
    for no, lines in pages:
        num = find_number(repair_labels(lines))
        key = invoice_key(num["value"]) if num else None
        text = "\n".join(l.text for l in lines)
        m = PAGE_OF.search(text)
        pg = int(m.group(1)) if m else None
        total = find_money(lines, "total")
        titled = any(TITLE.match(c.text) for l in lines[:8] for c in l.cells)
        if not cur:
            new = True
        elif pg and pg > 1:
            new = False
        elif key and cur_key:
            new = key != cur_key
        elif pg == 1:
            new = True
        else:
            new = bool(closed and (key or titled or total))
        if new and cur:
            groups.append(cur)
            cur, cur_key, closed = [], None, False
        cur.append(no)
        cur_key = cur_key or key
        closed = closed or bool(total)
    if cur:
        groups.append(cur)
    return groups


def looks_like_invoice(result):
    f = result["fields"]
    return bool((f["invoice_number"] and (f["total"] or result["line_items"] or f["invoice_date"]))
                or (f["total"] and (result["line_items"] or f["subtotal"] or f["invoice_date"])))
