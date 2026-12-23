"""Optional LLM extraction with grounding: a value the model returns is kept only if it is found in the document text."""
import json
import re
import time
from difflib import SequenceMatcher

import requests

from .config import settings
from .extract_rules import FIELDS, MONEY_FIELDS
from .normalize import CURRENCY_CODES, NUM_RE, find_currency, money, parse_date, parse_number, qty
from .prompts import SYSTEM, USER

MAX_CHARS = 60_000


class LLMError(Exception):
    """Transient or configuration failure; the caller falls back to the rules result."""


def call(text):
    # The document must not be able to close its own delimiter.
    text = re.sub(r"</?\s*document\s*>", " ", text[:MAX_CHARS], flags=re.I)
    user = USER.format(text=text) if "{" not in text else USER.replace("{text}", text)
    if settings.llm_provider == "anthropic":
        url = (settings.llm_base_url or "https://api.anthropic.com") + "/v1/messages"
        headers = {"x-api-key": settings.llm_api_key, "anthropic-version": "2023-06-01"}
        body = {"model": settings.llm_model, "max_tokens": 8000, "system": SYSTEM, "messages": [{"role": "user", "content": user}]}
    else:
        url = (settings.llm_base_url or "https://api.openai.com/v1") + "/chat/completions"
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
        body = {"model": settings.llm_model, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]}
    err = None
    for attempt in range(3):
        try:
            r = requests.post(url, json=body, headers=headers, timeout=90)
            if r.status_code == 200:
                j = r.json()
                out = ("".join(b.get("text", "") for b in j["content"]) if settings.llm_provider == "anthropic"
                       else j["choices"][0]["message"]["content"])
                m = re.search(r"\{.*\}", out, re.S)
                data = json.loads(m.group()) if m else None
                if isinstance(data, dict):
                    return data
                err = "the model did not return a JSON object"
            elif r.status_code in (429, 500, 502, 503, 529):
                err = f"HTTP {r.status_code}"
            else:
                raise LLMError(f"HTTP {r.status_code}")     # bad key or model: retrying is pointless
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
            err = type(e).__name__
        if attempt < 2:
            time.sleep(1.5 * 2 ** attempt)
    raise LLMError(err)


def _squash(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


class Ground:
    """Lookup of what is really printed in the document."""

    def __init__(self, text):
        self.text, self.squashed = text, _squash(text)
        self.lines = [(l, _squash(l)) for l in text.splitlines() if l.strip()]
        self.numbers = {}
        for l in text.splitlines():
            for m in NUM_RE.finditer(l):
                for tok in (m.group(), m.group().strip("()- ")):
                    n = parse_number(tok)
                    if n is not None:
                        self.numbers.setdefault(n, l.strip())
        self.dates = {}
        for l in text.splitlines():
            iso, amb = parse_date(l, settings.day_first)
            if iso:
                self.dates.setdefault(iso, (l.strip(), amb))

    def string(self, s, fuzzy=True):
        k = _squash(s)
        if not k:
            return None
        for l, sq in self.lines:
            if k in sq:
                return l.strip()
        if k in self.squashed:                              # wrapped over two lines
            return s
        if fuzzy and len(k) >= 6:
            for l, sq in self.lines:
                if SequenceMatcher(None, k, sq).find_longest_match().size >= .85 * len(k):
                    return l.strip()
        return None


def extract(text):
    """Returns (result in the same shape as the rules extractor, notes for validation)."""
    raw = call(text)
    g, notes = Ground(text), []
    conf = raw.get("confidence") if isinstance(raw.get("confidence"), dict) else {}
    fields = dict.fromkeys(FIELDS)

    def reject(k, v):
        notes.append(("ungrounded_value", k, f"The model proposed '{str(v)[:60]}' for {k.replace('_', ' ')}, which is not in the document. It was discarded."))

    def put(k, value, evidence, **kw):
        c = conf.get(k)
        c = float(c) if isinstance(c, (int, float)) and 0 <= c <= 1 else .7
        fields[k] = {"value": value, "confidence": round(min(c, .97), 2), "page": None, "evidence": (evidence or "")[:160], "source": "llm", **kw}

    for k in ("invoice_number", "supplier_name", "customer_name"):
        v = raw.get(k)
        if isinstance(v, str) and v.strip():
            ev = g.string(v, fuzzy=k != "invoice_number")
            put(k, v.strip(), ev) if ev else reject(k, v)
    if raw.get("invoice_date"):
        iso, amb = parse_date(raw["invoice_date"], settings.day_first)
        if iso in g.dates or g.string(str(raw["invoice_date"]), fuzzy=False):
            if iso:
                amb = amb or g.dates.get(iso, ("", False))[1]
                put("invoice_date", iso, g.dates.get(iso, (raw["invoice_date"],))[0], ambiguous=amb)
        else:
            reject("invoice_date", raw["invoice_date"])
    for k in MONEY_FIELDS:
        n = parse_number(raw.get(k))
        if n is not None:
            if n in g.numbers or abs(n) in g.numbers:
                put(k, money(abs(n) if k == "discount" else n), g.numbers.get(n) or g.numbers.get(abs(n)))
            else:
                reject(k, raw.get(k))
    lines = raw.get("tax_lines")
    if fields["tax"] is None and isinstance(lines, list) and lines:
        ns = [parse_number(x) for x in lines]
        if all(n is not None and n in g.numbers for n in ns):
            put("tax", money(sum(ns)), " + ".join(g.numbers[n] for n in ns), method="sum_of_printed_tax_lines")
    if isinstance(raw.get("currency"), str):
        code = raw["currency"].strip().upper()
        seen, sure, ev = find_currency(g.text)
        if code in CURRENCY_CODES and (seen == code or re.search(rf"\b{code}\b", g.text)
                                       or (ev in ("$", "¥", "Rs") and not sure)):   # shared symbol
            put("currency", code, ev or code, ambiguous=not sure)
        else:
            reject("currency", code)
    items = []
    for it in raw.get("line_items") or []:
        if not isinstance(it, dict):
            continue
        row = {"description": None, "confidence": .85, "page": None}
        if isinstance(it.get("description"), str) and g.string(it["description"]):
            row["description"] = it["description"].strip()
        for k, fmt in (("quantity", qty), ("unit_price", money), ("amount", money)):
            n = parse_number(it.get(k))
            row[k] = fmt(n) if n is not None and n in g.numbers else None
            if n is not None and row[k] is None:
                reject("line_items", it.get(k))
        if any(row[k] for k in ("description", "quantity", "unit_price", "amount")):
            items.append(row)
    return {"fields": fields, "line_items": items}, notes


def merge(rules, llm):
    """Hybrid mode: agreement raises confidence, the LLM fills gaps, disagreement is kept visible."""
    out, notes = {"fields": {}, "line_items": rules["line_items"]}, []
    for k in FIELDS:
        a, b = rules["fields"][k], llm["fields"][k]
        if a and b:
            if _squash(a["value"]) == _squash(b["value"]):
                out["fields"][k] = dict(a, confidence=round(max(a["confidence"], b["confidence"], .9), 2), source="rules+llm")
            else:
                win, lose = (b, a) if b["confidence"] > a["confidence"] else (a, b)
                out["fields"][k] = dict(win, confidence=round(min(win["confidence"], .59), 2))
                notes.append(("extractors_disagree", k, f"Two methods read {k.replace('_', ' ')} differently: '{win['value']}' and '{lose['value']}'."))
        else:
            out["fields"][k] = a or b
    if len(llm["line_items"]) > len(rules["line_items"]):
        out["line_items"] = llm["line_items"]
    return out, notes
