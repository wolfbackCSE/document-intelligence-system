"""Runs a labeled folder through the real pipeline (queue + worker processes) and reports measured metrics.

python eval/evaluate.py DATASET_DIR --out eval/results/name.json [--workers N]
DATASET_DIR/labels.json: {"file.pdf": {"condition": str, "invoices": [{"invoice_number": ..., "line_items": [...]}]}}
A file whose label is {"expect": "failed"} must be rejected or fail cleanly.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")


def eq(k, a, b):
    from docint.normalize import parse_number
    if a is None or b is None:
        return a is b
    if k in ("subtotal", "tax", "total", "quantity", "unit_price", "amount"):
        return parse_number(a) == parse_number(b)
    norm = lambda s: " ".join(str(s).lower().replace(".", "").replace(",", "").split())
    return norm(a) == norm(b)


def score_items(gold, got):
    """A line is correct only if quantity, unit price and amount are all exact; descriptions are scored apart."""
    left, ok, desc = list(got), 0, 0
    for g in gold:
        m = next((x for x in left if all(eq(k, g[k], x[k]) for k in ("quantity", "unit_price", "amount"))), None)
        if m:
            left.remove(m)
            ok += 1
            desc += SequenceMatcher(None, g["description"].lower(), (m["description"] or "").lower()).ratio() >= .9
    return ok, desc


def pair(gold, got):
    """Match extracted to labeled invoices by number, then total, then order."""
    left, pairs = list(got), []
    for g in gold:
        val = lambda x, k: x["fields"][k]["value"] if x["fields"][k] else None
        m = next((x for x in left if g["invoice_number"] and eq("invoice_number", g["invoice_number"], val(x, "invoice_number"))), None) or \
            next((x for x in left if eq("total", g["total"], val(x, "total"))), None) or (left[0] if len(gold) == 1 and left else None)
        if m:
            left.remove(m)
        pairs.append((g, m))
    return pairs, left


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--workers", type=int, default=os.cpu_count())
    p.add_argument("--errors", type=int, default=0, help="print this many wrong fields")
    a = p.parse_args()
    labels = json.loads((a.data / "labels.json").read_text())
    tmp = tempfile.TemporaryDirectory()
    os.environ.update(DOCINT_DATA_DIR=tmp.name, DOCINT_AUTH_DISABLED="1")
    from docint import api, db, store
    from docint.config import reload_settings, settings
    reload_settings()
    db.init()
    worker = subprocess.Popen([sys.executable, "-m", "docint.worker", str(a.workers)], cwd=ROOT, stdout=subprocess.DEVNULL)
    t0, ids, rejected = time.time(), {}, {}
    for name in labels:
        with open(a.data / name, "rb") as f:
            r = api._store_upload(f, name, "eval", False)
        if r["accepted"]:
            ids[name] = r["id"]
        else:
            rejected[name] = r["error"]["code"]
    while db.one("SELECT COUNT(*) n FROM documents WHERE status IN ('queued','processing')")["n"]:
        time.sleep(.1)
    wall = time.time() - t0
    worker.terminate()
    worker.wait()

    ok, tot, inv_n, inv_d = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int)
    li = defaultdict(lambda: [0, 0, 0, 0])
    whole, whole_n, extra, missing, shown = defaultdict(int), defaultdict(int), 0, 0, 0
    flagged_wrong = wrong_recs = clean_right = right_recs = 0
    latency, statuses, clean_fail, expect_fail, pages = [], defaultdict(int), 0, 0, 0
    for name, lab in labels.items():
        d = db.one("SELECT * FROM documents WHERE id=?", (ids[name],)) if name in ids else None
        if lab.get("expect") == "failed":
            expect_fail += 1
            clean_fail += (d is None or d["status"] == "failed")
            continue
        statuses[d["status"] if d else "rejected"] += 1
        cond = lab["condition"]
        if not d or d["status"] == "failed":
            got = []
        else:
            latency.append(d["finished_at"] - d["started_at"])
            pages += d["page_count"]
            got = [store.load_record(r["id"]) for r in db.rows("SELECT id FROM records WHERE document_id=? ORDER BY id", (d["id"],))]
        pairs, left = pair(lab["invoices"], got)
        extra += len(left)
        for g, x in pairs:
            missing += x is None
            all_ok = x is not None
            for k in FIELDS:
                v = x["fields"][k]["value"] if x and x["fields"][k] else None
                if g[k] is None:                             # not printed: anything returned is an invention
                    inv_d[cond] += 1
                    inv_n[cond] += v is not None
                    good = v is None
                else:
                    good = eq(k, g[k], v)
                    tot[cond, k] += 1
                    ok[cond, k] += good
                if not good and shown < a.errors:
                    shown += 1
                    print(f"  {name} {k}: expected {g[k]!r}, got {v!r}  <- {(x['fields'][k] or {}).get('evidence') if x and x['fields'][k] else None}")
                all_ok &= good
            gi, xi = g["line_items"], x["line_items"] if x else []
            n_ok, n_desc = score_items(gi, xi)
            L = li[cond]
            L[0] += n_ok; L[1] += len(gi); L[2] += len(xi); L[3] += n_desc
            if n_ok < len(gi) and shown < a.errors:
                shown += 1
                print(f"  {name} items: {n_ok}/{len(gi)} correct, {len(xi)} returned")
            whole_n[cond] += 1
            whole[cond] += all_ok
            if x:
                items_ok = n_ok == len(gi) == len(xi)
                if all_ok and items_ok:
                    right_recs += 1
                    clean_right += x["status"] == "valid"
                else:
                    wrong_recs += 1
                    flagged_wrong += x["status"] == "needs_review"
    conds = sorted({c for c, _ in tot})
    pct = lambda n, d: round(100 * n / d, 1) if d else None
    lat = sorted(latency)
    res = {
        "files": len(labels) - expect_fail, "invoices": sum(whole_n.values()), "pages": pages, "workers": a.workers, "extractor": settings.extractor,
        "field_accuracy_pct": {c: {k: pct(ok[c, k], tot[c, k]) for k in FIELDS} for c in conds},
        "field_accuracy_overall_pct": {c: pct(sum(ok[c, k] for k in FIELDS), sum(tot[c, k] for k in FIELDS)) for c in conds}
        | {"all": pct(sum(ok.values()), sum(tot.values()))},
        "all_header_fields_correct_pct": {c: pct(whole[c], whole_n[c]) for c in conds},
        "line_items_pct": {c: {"recall": pct(L[0], L[1]), "precision": pct(L[0], L[2]), "description_ok": pct(L[3], L[0])} for c, L in li.items() if L[1]},
        "invented_values": {c: f"{inv_n[c]} of {inv_d[c]} absent fields" for c in conds if inv_d[c]},
        "invoices_missed": missing, "invoices_extra": extra,
        "review_flagging": {"wrong_records_flagged": f"{flagged_wrong} of {wrong_recs}", "correct_records_passed_without_review": f"{clean_right} of {right_recs}"},
        "document_status": dict(statuses),
        "document_success_rate_pct": pct(sum(v for k, v in statuses.items() if k not in ("failed", "rejected")), sum(statuses.values())),
        "document_failure_rate_pct": pct(sum(v for k, v in statuses.items() if k in ("failed", "rejected")), sum(statuses.values())),
        "broken_files_failing_cleanly": f"{clean_fail} of {expect_fail}" if expect_fail else None,
        "time_s": {"wall": round(wall, 1), "median_per_document": round(lat[len(lat) // 2], 2), "p95_per_document": round(lat[int(.95 * (len(lat) - 1))], 2),
                   "pages_per_second": round(pages / wall, 2)},
    }
    print(json.dumps(res, indent=1))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
