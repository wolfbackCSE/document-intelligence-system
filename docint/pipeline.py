"""The processing stages. ingest -> pages (parallel, any worker) -> finalize."""
import time
from concurrent.futures import ThreadPoolExecutor

from . import db, extract_llm, extract_rules as rules, jobs, reader, search, sheets, store
from .config import settings
from .errors import PermanentError
from .layout import pack, text_of, to_lines, unpack
from .normalize import invoice_key
from .validate import validate


def file_path(doc):
    return settings.files_dir / doc["id"]


def run_job(job):
    doc = db.one("SELECT * FROM documents WHERE id=?", (job["document_id"],))
    if not doc or doc["run"] != job["run"]:
        with db.tx() as c:
            jobs.done(c, job)
        return
    {"ingest": ingest, "pages": pages, "finalize": finalize}[job["kind"]](job, doc)


# ---------------------------------------------------------------- 1. open the file, plan the work
def ingest(job, doc):
    path = file_path(doc)
    if doc["kind"] in ("xlsx", "xls", "csv"):
        with db.tx() as c:
            c.execute("UPDATE documents SET status='processing', started_at=COALESCE(started_at, ?) WHERE id=?", (time.time(), doc["id"]))
        return spreadsheet(job, doc, path)
    if doc["kind"] == "pdf":
        pdf = reader.open_pdf(path)
        n = len(pdf)
        pdf.close()
    else:
        im, n = reader.open_image(path)
        im.close()
    if n > settings.max_pages:
        raise PermanentError("too_large", f"The document has {n} pages; the limit is {settings.max_pages}.")
    step = settings.pages_per_job
    parts = [(a, min(a + step, n)) for a in range(0, n, step)]
    with db.tx() as c:
        if not jobs.owns(c, job):
            return
        c.execute("DELETE FROM pages WHERE document_id=?", (doc["id"],))
        c.execute("UPDATE documents SET status='processing', page_count=?, pages_done=0, pages_failed=0, chunks_left=?, started_at=COALESCE(started_at, ?) WHERE id=?",
                  (n, len(parts), time.time(), doc["id"]))
        for i, (a, b) in enumerate(parts):
            # later chunks get a lower priority, so one 1000-page file cannot starve small uploads
            jobs.enqueue(c, doc["id"], doc["run"], "pages", {"from": a, "to": b}, priority=5 + min(i, 100))
        jobs.done(c, job)
        db.log(c, doc["id"], "opened", {"pages": n, "jobs": len(parts)})


# ---------------------------------------------------------------- 2. read a range of pages
def pages(job, doc):
    path, out = file_path(doc), []
    src = reader.open_pdf(path) if doc["kind"] == "pdf" else reader.open_image(path)[0]
    try:
        for i in range(job["payload"]["from"], job["payload"]["to"]):
            t = time.perf_counter()
            try:
                words, method, conf = (reader.read_pdf_page if doc["kind"] == "pdf" else reader.read_image_page)(src, i)
                row = (doc["id"], i + 1, method, conf, text_of(words), pack(words), None)
            except Exception as e:                          # one bad page must not lose the other 999
                row = (doc["id"], i + 1, "failed", None, "", None, f"{type(e).__name__}: {e}"[:300])
            out.append(row + ((time.perf_counter() - t) * 1000,))
    finally:
        src.close()
    failed = sum(r[2] == "failed" for r in out)
    with db.tx() as c:
        if not jobs.owns(c, job):
            return
        c.executemany("INSERT OR REPLACE INTO pages(document_id, page_no, method, ocr_conf, text, layout, error, ms) VALUES (?,?,?,?,?,?,?,?)", out)
        left = c.execute("UPDATE documents SET pages_done=pages_done+?, pages_failed=pages_failed+?, chunks_left=chunks_left-1 WHERE id=? RETURNING chunks_left",
                         (len(out), failed, doc["id"])).fetchone()[0]
        jobs.done(c, job)
        if left == 0:
            jobs.enqueue(c, doc["id"], doc["run"], "finalize", priority=1)


# ---------------------------------------------------------------- 3. extract, validate, index
def interpret(lines, text):
    """One invoice through the configured extractor -> (result, notes)."""
    base = rules.extract(lines) if settings.extractor != "llm" else None
    if settings.extractor == "rules":
        return base, []
    if settings.extractor == "hybrid":
        # The LLM is only paid for when the free result is incomplete, uncertain or inconsistent.
        issues = validate(dict(base, record_type="invoice"))
        if not any(i["severity"] in ("error", "warning") for i in issues):
            return base, []
    try:
        res, notes = extract_llm.extract(text)
    except extract_llm.LLMError as e:
        res = base or rules.extract(lines)
        return res, [("llm_unavailable", None, f"The AI service failed ({e}); rule-based extraction was used.")]
    if base is None:
        return res, notes
    merged, more = extract_llm.merge(base, res)
    return merged, notes + more


def finalize(job, doc):
    rows = db.connect().execute("SELECT page_no, method, layout, text, ocr_conf FROM pages WHERE document_id=? ORDER BY page_no", (doc["id"],)).fetchall()
    if rows and all(r["method"] == "failed" for r in rows):
        raise PermanentError("unreadable", "None of the pages could be read.")
    by_page, texts = {}, {}
    for r in rows:
        if r["method"] != "failed":
            by_page[r["page_no"]] = to_lines(unpack(r["layout"]), r["page_no"])
            texts[r["page_no"]] = r["text"]
    groups = [g for g in rules.segment(list(by_page.items())) if any(by_page[p] for p in g)]
    work = [(g, [l for p in g for l in by_page[p]], "\n".join(texts[p] for p in g)) for g in groups]
    if settings.extractor == "rules":
        results = [interpret(l, t) for _, l, t in work]
    else:
        with ThreadPoolExecutor(settings.llm_concurrency) as ex:
            results = list(ex.map(lambda w: interpret(w[1], w[2]), work))
    recs, conf = [], {r["page_no"]: r["ocr_conf"] for r in rows if r["method"] == "ocr"}
    for (g, lines, _), (res, notes) in zip(work, results):
        worst = min((conf[p] for p in g if p in conf), default=1)
        if worst < settings.min_scan_quality:
            notes = notes + [("poor_scan", None, f"The scan is hard to read (OCR confidence {worst:.0%}). Compare all values with the page image.")]
        # An invoice whose AI values were all discarded must reach a reviewer, not disappear.
        if rules.looks_like_invoice(res) or (settings.extractor != "rules" and rules.looks_like_invoice(rules.extract(lines))):
            recs.append((dict(res, record_type="invoice", notes=notes), g))
    page_chunks = [(p, texts[p]) for p in texts if texts[p].strip()]
    commit(job, doc, recs, page_chunks)


def spreadsheet(job, doc, path):
    recs, page_rows, chunks = [], [], []
    for no, (name, rows, notes) in enumerate(sheets.load(path, doc["kind"]), 1):
        text = sheets.sheet_text(rows)
        page_rows.append((doc["id"], no, name, "sheet", text[:2_000_000]))
        chunks += [(no, text[i:i + 3000]) for i in range(0, min(len(text), 300_000), 3000)]
        table = sheets.find_table(rows)
        if table:
            found = sheets.read_table(rows, table[0], table[1], no, name)
        else:
            res = rules.extract(to_lines(sheets.as_words(rows), no))
            for x in res["fields"].values():
                if x:
                    x["evidence"] = f"{name}: {x['evidence']}"[:160]
            found = [dict(res, record_type="invoice", notes=[])] if rules.looks_like_invoice(res) else []
        for r in found:
            r["notes"] += [("sheet_note", None, n) for n in notes]
            recs.append((r, [no]))
    if not page_rows or not any(p[4] for p in page_rows):
        raise PermanentError("empty_file", "The spreadsheet has no data.")
    with db.tx() as c:
        if not jobs.owns(c, job):
            return
        c.execute("DELETE FROM pages WHERE document_id=?", (doc["id"],))
        c.executemany("INSERT INTO pages(document_id, page_no, label, method, text) VALUES (?,?,?,?,?)", page_rows)
        c.execute("UPDATE documents SET page_count=?, pages_done=? WHERE id=?", (len(page_rows), len(page_rows), doc["id"]))
    commit(job, doc, recs, chunks)


def commit(job, doc, recs, page_chunks):
    # Embedding happens outside the write transaction so other workers are not blocked.
    texts = [store.record_text(r) for r, _ in recs] + [t[:3000] for _, t in page_chunks]
    vecs = search.embed(texts) if texts else []
    page_to_rec = {}
    with db.tx() as c:
        if not jobs.owns(c, job):
            return
        old_keys = {r[0] for r in c.execute("SELECT DISTINCT invoice_key FROM records WHERE document_id=?", (doc["id"],))}
        c.execute("DELETE FROM records WHERE document_id=?", (doc["id"],))
        c.execute("DELETE FROM chunks WHERE document_id=?", (doc["id"],))
        ids, chunks = [], []
        for (r, pg) in recs:
            rid = store.save_record(c, doc["id"], r, pg)
            ids.append(rid)
            chunks.append((rid, pg[0], store.record_text(r)))
            if r["record_type"] == "invoice" and doc["kind"] in ("pdf", "image"):
                page_to_rec.update({p: rid for p in pg})
        chunks += [(page_to_rec.get(p), p, t[:3000]) for p, t in page_chunks]
        search.index_chunks(c, doc["id"], chunks, vecs)
        review = sum(store.revalidate(c, rid) == "needs_review" for rid in ids)
        keys = old_keys | {invoice_key(r["fields"]["invoice_number"]["value"]) for r, _ in recs if r["fields"]["invoice_number"]}
        for k in keys:
            for s in store.siblings(c, k, set(ids)):
                store.revalidate(c, s)
        c.execute("UPDATE documents SET status='completed', error_code=?, error=?, finished_at=? WHERE id=?",
                  (None if recs else "no_invoice_found", None if recs else "The file was read, but no invoice was recognised in it.", time.time(), doc["id"]))
        store.refresh_document_status(c, doc["id"])
        jobs.done(c, job)
        db.log(c, doc["id"], "processed", {"records": len(ids), "needs_review": review, "extractor": settings.extractor})
