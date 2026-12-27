"""Parsing of numbers, dates, currencies and names. Anything unparseable becomes None, never a guess."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

NUM_RE = re.compile(r"\(?[-\u2212]?\s?\d(?:[\d.,'\u00a0]*\d)?\)?-?")
CURRENCY_CODES = ("USD EUR GBP BDT INR JPY CNY AUD CAD CHF SGD AED SAR MYR PKR LKR NPR HKD NZD SEK NOK DKK "
                  "PLN CZK ZAR BRL MXN KRW THB IDR PHP VND TRY").split()
# symbol -> (code, is the symbol unambiguous?)
SYMBOLS = {"€": ("EUR", True), "£": ("GBP", True), "₹": ("INR", True), "৳": ("BDT", True),
           "₩": ("KRW", True), "฿": ("THB", True), "₫": ("VND", True), "₺": ("TRY", True),
           "¥": ("JPY", False), "$": ("USD", False)}
PREFIXED_DOLLARS = {"US$": "USD", "A$": "AUD", "AU$": "AUD", "C$": "CAD", "CA$": "CAD", "HK$": "HKD",
                    "S$": "SGD", "NZ$": "NZD"}
_CUR = re.compile(r"(?:\b(?:%s)\b|\bTk\.?|\bRs\.?|\bRM(?![A-Za-z])|(?:US|AU|A|CA|C|HK|S|NZ)?\$|[€£₹৳₩฿₫₺¥])" % "|".join(CURRENCY_CODES))


def parse_number(value):
    """'1,234.50', '1.234,50', '1 234,50', '1,23,456.00', '(12.00)', '$5' -> Decimal; otherwise None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return clean(Decimal(repr(round(value, 6))))
    s = _CUR.sub("", str(value)).strip().replace("\u2212", "-")
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or s.endswith("-")
    s = s.strip("()-+ ")
    s = re.sub(r"(?<=\d)[\s\u00a0'](?=\d{3}(?:\D|$))", "", s)   # space / apostrophe thousands
    s = re.sub(r"([.,])\s+(?=\d{2}$)", r"\1", s)                 # OCR gap: '12. 50'
    if not re.fullmatch(r"\d[\d.,]*", s) or s[-1] in ".,":
        return None
    dot, comma = s.rfind("."), s.rfind(",")
    if dot >= 0 and comma >= 0:
        dec = "." if dot > comma else ","
        if s.count(dec) > 1:
            return None
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif dot >= 0 or comma >= 0:
        sep = "." if dot >= 0 else ","
        parts = s.split(sep)
        grouped = all(len(p) == 3 for p in parts[1:]) and 1 <= len(parts[0]) <= 3
        if len(parts) > 2 and len(parts[-1]) == 2 and all(len(p) == 3 for p in parts[1:-1]) and len(parts[0]) <= 3 and sep == ".":
            s = "".join(parts[:-1]) + "." + parts[-1]             # OCR read a comma as a dot: 12.535.12
        elif len(parts) > 2:
            if not (grouped or (sep == "," and len(parts[-1]) == 3 and all(len(p) == 2 for p in parts[1:-1]))):
                return None
            s = "".join(parts)
        elif sep == "," and grouped and parts[0] != "0":
            s = "".join(parts)                                    # 1,234 = thousands
        else:
            s = s.replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return clean(-d if neg else d)


def clean(d: Decimal) -> Decimal:
    """Keep at least cents, drop meaningless trailing zeros."""
    d = d.normalize()
    exp = d.as_tuple().exponent
    return d.quantize(Decimal("0.01")) if exp > -2 else d


def money(d):
    return None if d is None else format(clean(d), "f")


def qty(d):
    if d is None:
        return None
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
MONTHS.update({"sept": 9})
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?"
DATE_RES = [
    ("ymd", re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")),
    ("dMy", re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]*(?:of\s+)?" + _MON + r"[\s\-/.,]*(\d{4}|\d{2})\b", re.I)),
    ("Mdy", re.compile(r"\b" + _MON + r"\s*(\d{1,2})(?:st|nd|rd|th)?[\s,.\-/]+(\d{4})\b", re.I)),
    ("num", re.compile(r"\b(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})\b")),
]


def parse_date(value, day_first=True):
    """Returns (iso_date | None, ambiguous: bool)."""
    if isinstance(value, datetime):
        return value.date().isoformat(), False
    if isinstance(value, date):
        return value.isoformat(), False
    s = str(value or "")
    for kind, rx in DATE_RES:
        m = rx.search(s)
        if not m:
            continue
        ambiguous = False
        if kind == "ymd":
            y, mo, d = map(int, m.groups())
        elif kind == "dMy":
            d, mo, y = int(m[1]), MONTHS[m[2].lower()[:3]], int(m[3])
        elif kind == "Mdy":
            mo, d, y = MONTHS[m[1].lower()[:3]], int(m[2]), int(m[3])
        else:
            a, b, y = int(m[1]), int(m[3]), int(m[4])
            if a > 12:
                d, mo = a, b
            elif b > 12:
                mo, d = a, b
            else:
                d, mo = (a, b) if day_first else (b, a)
                ambiguous = a != b
        if y < 100:
            y += 2000
        try:
            if not 1990 <= y <= 2100:
                return None, False
            return date(y, mo, d).isoformat(), ambiguous
        except ValueError:
            return None, False
    return None, False


def find_currency(text):
    """Returns (code | None, certain: bool, evidence). Explicit codes win over symbols; conflicts yield None."""
    text = text or ""
    codes = re.findall(r"\b(%s)\b" % "|".join(CURRENCY_CODES), text)
    codes += [PREFIXED_DOLLARS[m] for m in re.findall(r"(?:US|AU|A|CA|C|HK|S|NZ)\$", text)]
    if re.search(r"\bRM\s*\d|\(\s*RM\s*\)|\b(?:total|amount|price)\s+RM\b", text, re.I):
        codes.append("MYR")                                  # Malaysian ringgit is printed as RM
    if codes:
        uniq = set(codes)
        if len(uniq) == 1:
            return codes[0], True, codes[0]
        return None, False, " / ".join(sorted(uniq))
    if re.search(r"\bTk\.?\s*\d|\bTaka\b", text):
        return "BDT", True, "Tk"
    found = {ch for ch in text if ch in SYMBOLS}
    if "$" in found and not re.search(r"\$\s?\d[\d,. ]*(?![\d/])|\(\s*\$\s*\)|\$\s*$", text, re.M):
        found.discard("$")                                   # OCR reads 'SS21/39' as '$821/39'
    if len(found) == 1:
        ch = found.pop()
        return SYMBOLS[ch][0], SYMBOLS[ch][1], ch
    if re.search(r"\bRs\.?\s*\d", text):
        return "INR", False, "Rs"
    return None, False, None


def invoice_key(s):
    """Matching key: case, punctuation and the usual OCR confusions are ignored."""
    k = re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    return k.translate(str.maketrans("OIL", "011")) or None


_SUFFIX = r"\b(limited|ltd|llc|inc|incorporated|corp|corporation|gmbh|plc|pvt|private|co|company|sa|ag|bv|srl|llp|pty|sdn|bhd|enterprise)\b"


def name_key(s):
    k = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    short = re.sub(r"\s+", " ", re.sub(_SUFFIX, " ", k)).strip()
    return short or re.sub(r"\s+", " ", k).strip() or None
