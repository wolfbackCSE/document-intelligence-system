"""REST API and static frontend. Run with: uvicorn docint.api:app"""
import csv
import hashlib
import hmac
import io
import json
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
from multiprocessing import get_context

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import crossverify, db, jobs, search, store
from .config import ROOT, settings
from .errors import PermanentError
from .extract_rules import FIELDS, MONEY_FIELDS
from .files import sniff
from .normalize import invoice_key, money, name_key, parse_date, parse_number, qty


def err(status, code, message):
    raise HTTPException(status, detail={"code": code, "message": message})


def _int(req, name, default, lo, hi):
    try:
        return min(max(int(req.query_params.get(name, default)), lo), hi)
    except ValueError:
        err(422, "invalid_parameter", f"'{name}' must be a whole number.")


# ---------------------------------------------------------------- security middleware (plain ASGI)
class Guard:
    """API key, rate limit, request size limit and security headers."""

    def __init__(self, app):
        self.app, self.hits, self.lock = app, defaultdict(deque), threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope)
        path = scope["path"]

        async def send2(msg):
            if msg["type"] == "http.response.start":
                h = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
                     (b"content-security-policy", b"default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")]
                if path.startswith("/api/"):
                    h.append((b"cache-control", b"no-store"))
                msg = {**msg, "headers": [*msg.get("headers", []), *h]}
            await send(msg)

        def deny(status, code, message, **headers):
            return JSONResponse({"error": {"code": code, "message": message}}, status, headers=headers)(scope, receive, send2)

        if not path.startswith("/api/") or path == "/api/health":
            return await self.app(scope, receive, send2)
        actor = "anonymous"
        if not settings.auth_disabled:
            key = req.headers.get("x-api-key") or req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            ok = [hmac.compare_digest(key.encode(), k.encode()) for k in settings.api_keys]
            if not any(ok):
                if self._limited("bad:" + (req.client.host if req.client else "?"), 30):
                    return await deny(429, "rate_limited", "Too many failed attempts.", **{"Retry-After": "60"})
                return await deny(401, "unauthorized", "A valid API key is required.")
            actor = "key-" + hashlib.sha256(key.encode()).hexdigest()[:8]
        if self._limited(actor, settings.rate_limit_per_min):
            return await deny(429, "rate_limited", "Too many requests.", **{"Retry-After": "10"})
        scope.setdefault("state", {})["actor"] = actor

        limit = (settings.max_upload_mb if path == "/api/documents" else 2) * 1024 * 1024 + 65536
        try:
            if int(req.headers.get("content-length") or 0) > limit:
                return await deny(413, "too_large", f"The request is larger than {limit // 1048576} MB.")
        except ValueError:
            return await deny(400, "bad_request", "Invalid Content-Length.")
        seen = 0

        async def receive2():                                # also covers chunked bodies without a length
            nonlocal seen
            m = await receive()
            seen += len(m.get("body", b""))
            if seen > limit:
                raise HTTPException(413, detail={"code": "too_large", "message": "The request is too large."})
            return m

        await self.app(scope, receive2, send2)

    def _limited(self, who, per_min):
        now = time.monotonic()
        with self.lock:
            q = self.hits[who]
            while q and q[0] < now - 60:
                q.popleft()
            if len(q) >= per_min:
                return True
            q.append(now)
            if len(self.hits) > 10_000:
                self.hits.clear()
        return False


# ---------------------------------------------------------------- documents
def doc_or_404(doc_id):
    d = db.one("SELECT * FROM documents WHERE id=?", (doc_id,))
    return d or err(404, "not_found", "Document not found.")


def doc_json(d):
    n = d.get("page_count") or 0
    st = d["status"]
    d = {k: d[k] for k in ("id", "filename", "kind", "size_bytes", "status", "page_count", "pages_done", "pages_failed", "error_code", "error",
                           "created_at", "started_at", "finished_at")}
    d["progress"] = 1.0 if st in ("completed", "needs_review", "failed") else round(.95 * d["pages_done"] / n, 3) if n else 0.0
    return d


def _store_upload(f, filename, actor, allow_duplicate):
    name = re.sub(r"[\x00-\x1f/\\]", "_", filename or "").strip()[-200:] or "unnamed"
    head = f.read(4096)
    try:
        kind = sniff(name, head)
    except PermanentError as e:
        return {"filename": name, "accepted": False, "error": {"code": e.code, "message": str(e)}}
    doc_id, h, size = uuid.uuid4().hex, hashlib.sha256(), 0
    path = settings.files_dir / doc_id                       # the user's file name never touches the disk
    f.seek(0)
    with open(path, "wb") as out:
        while b := f.read(1 << 20):
            h.update(b)
            size += len(b)
            out.write(b)
    with db.tx() as c:
        dup = c.execute("SELECT id, filename, status FROM documents WHERE sha256=? AND status<>'failed' LIMIT 1", (h.hexdigest(),)).fetchone()
        if dup and not allow_duplicate:
            path.unlink()
            return {"filename": name, "accepted": False, "duplicate_of": dup["id"],
                    "error": {"code": "duplicate_file", "message": f"This exact file was already uploaded as {dup['filename']}."}}
        c.execute("INSERT INTO documents(id, filename, kind, sha256, size_bytes, status, created_at) VALUES (?,?,?,?,?,'queued',?)",
                  (doc_id, name, kind, h.hexdigest(), size, time.time()))
        jobs.enqueue(c, doc_id, 1, "ingest", priority=2)
        db.log(c, doc_id, "uploaded", {"filename": name, "bytes": size}, actor=actor)
    return {"filename": name, "accepted": True, "id": doc_id, "status": "queued"}


async def upload(req):
    if "multipart/form-data" not in req.headers.get("content-type", ""):
        err(415, "multipart_required", "Send files as multipart/form-data in the field 'files'.")
    async with req.form(max_files=settings.max_files_per_upload, max_fields=20) as form:
        files = [f for f in form.getlist("files") if hasattr(f, "file")]
        if not files:
            err(422, "no_files", "No files were sent in the field 'files'.")
        allow = str(form.get("allow_duplicate", "")).lower() in ("1", "true")
        out = [await run_in_threadpool(_store_upload, f.file, f.filename, req.state.actor, allow) for f in files]
    return JSONResponse({"documents": out}, 202 if any(o["accepted"] for o in out) else 422)


def list_documents(req):
    limit, offset = _int(req, "limit", 50, 1, 200), _int(req, "offset", 0, 0, 10**9)
    w, a = [], []
    if s := req.query_params.get("status"):
        w.append("status IN ('queued','processing')" if s == "processing" else "status=?")
        a += [] if s == "processing" else [s]
    if s := req.query_params.get("ids"):
        ids = s.split(",")[:200]
        w.append(f"id IN ({','.join('?' * len(ids))})")
        a += ids
    where = "WHERE " + " AND ".join(w) if w else ""
    total = db.one(f"SELECT COUNT(*) n FROM documents {where}", a)["n"]
    docs = db.rows(f"SELECT *, (SELECT COUNT(*) FROM records r WHERE r.document_id=documents.id) records, "
                   f"(SELECT COUNT(*) FROM records r WHERE r.document_id=documents.id AND r.status='needs_review') to_review "
                   f"FROM documents {where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?", (*a, limit, offset))
    return JSONResponse({"total": total, "documents": [dict(doc_json(d), records=d["records"], to_review=d["to_review"]) for d in docs]})


def get_document(req):
    d = doc_or_404(req.path_params["id"])
    out = doc_json(d)
    out["pages"] = db.rows("SELECT page_no, label, method, ocr_conf, error, ms FROM pages WHERE document_id=? ORDER BY page_no LIMIT 5000", (d["id"],))
    out["records"] = _records("r.document_id=?", (d["id"],), 5000, 0)
    out["history"] = [dict(h, detail=json.loads(h["detail"])) for h in db.rows(
        "SELECT id, record_id, at, actor, event, detail FROM history WHERE document_id=? ORDER BY id DESC LIMIT 200", (d["id"],))]
    return JSONResponse(out)


def delete_document(req):
    d = doc_or_404(req.path_params["id"])
    with db.tx() as c:
        keys = [r[0] for r in c.execute("SELECT DISTINCT invoice_key FROM records WHERE document_id=? AND invoice_key IS NOT NULL", (d["id"],))]
        c.execute("DELETE FROM documents WHERE id=?", (d["id"],))
        docs = set()
        for k in keys:
            for s in store.siblings(c, k):
                store.revalidate(c, s)
                docs.add(c.execute("SELECT document_id FROM records WHERE id=?", (s,)).fetchone()[0])
        for x in docs:
            store.refresh_document_status(c, x)
        db.log(c, d["id"], "deleted", {"filename": d["filename"]}, actor=req.state.actor)
    (settings.files_dir / d["id"]).unlink(missing_ok=True)
    return Response(status_code=204)


def reprocess(req):
    d = doc_or_404(req.path_params["id"])
    if d["status"] in ("queued", "processing"):
        err(409, "in_progress", "The document is still being processed.")
    manual = db.one("SELECT COUNT(*) n FROM history h JOIN records r ON r.id=h.record_id WHERE h.document_id=? AND h.event='corrected'", (d["id"],))["n"]
    if manual and req.query_params.get("force") != "true":
        err(409, "has_corrections", "Reprocessing replaces manual corrections. Repeat with force=true to continue.")
    with db.tx() as c:
        run = c.execute("UPDATE documents SET run=run+1, status='queued', error=NULL, error_code=NULL, pages_done=0, pages_failed=0, page_count=NULL,"
                        " started_at=NULL, finished_at=NULL WHERE id=? RETURNING run", (d["id"],)).fetchone()[0]
        c.execute("DELETE FROM jobs WHERE document_id=? AND state<>'running'", (d["id"],))
        jobs.enqueue(c, d["id"], run, "ingest", priority=2)
        db.log(c, d["id"], "reprocess", {"run": run}, actor=req.state.actor)
    return JSONResponse({"id": d["id"], "status": "queued"}, 202)


def get_file(req):
    d = doc_or_404(req.path_params["id"])
    return FileResponse(settings.files_dir / d["id"], media_type="application/octet-stream", filename=d["filename"])


def get_page(req):
    d = doc_or_404(req.path_params["id"])
    p = db.one("SELECT page_no, label, method, ocr_conf, text, error FROM pages WHERE document_id=? AND page_no=?", (d["id"], req.path_params["n"]))
    return JSONResponse(p or err(404, "not_found", "Page not found."))


def _render(path, kind, n):
    """Runs in a separate process: file parsers never run inside the API, and pdfium is not thread-safe."""
    from . import reader
    if kind == "pdf":
        pdf = reader.open_pdf(path)
        w, h = pdf[n].get_size()
        im = pdf[n].render(scale=1400 / max(w, h)).to_pil().convert("RGB")
    else:
        im = reader.image_frame(reader.open_image(path)[0], n)
        im.thumbnail((1400, 1400))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return buf.getvalue()


_pool, _pool_lock = None, threading.Lock()


def get_page_image(req):
    global _pool
    d, n = doc_or_404(req.path_params["id"]), req.path_params["n"]
    if d["kind"] not in ("pdf", "image") or not 1 <= n <= (d["page_count"] or 0):
        err(404, "not_found", "There is no image for this page.")
    with _pool_lock:
        _pool = _pool or ProcessPoolExecutor(1, mp_context=get_context("spawn"))
        pool = _pool
    try:
        data = pool.submit(_render, settings.files_dir / d["id"], d["kind"], n - 1).result(timeout=30)
    except BrokenProcessPool:
        _pool = None
        err(422, "unreadable", "This page could not be rendered.")
    except Exception:
        err(422, "unreadable", "This page could not be rendered.")
    return Response(data, media_type="image/jpeg")


# ---------------------------------------------------------------- records
RECORD_COLS = ("r.id, r.document_id, d.filename, r.record_type, r.page_from, r.page_to, r.invoice_number, r.invoice_date, r.supplier_name, r.customer_name, "
               "r.currency, r.subtotal, r.tax, r.total, r.status, r.version")


def _records(where, args, limit, offset):
    recs = db.rows(f"SELECT {RECORD_COLS}, (SELECT COUNT(*) FROM validation_issues v WHERE v.record_id=r.id AND v.severity<>'info') issues "
                   f"FROM records r JOIN documents d ON d.id=r.document_id {'WHERE ' + where if where else ''} ORDER BY r.id DESC LIMIT ? OFFSET ?", (*args, limit, offset))
    return recs[::-1] if where.startswith("r.document_id") else recs


def _filters(req):
    f = dict(req.query_params)
    for k in ("min_total", "max_total"):
        if f.get(k):
            try:
                f[k] = float(f[k])
            except ValueError:
                err(422, "invalid_parameter", f"'{k}' must be a number.")
    for k in ("date_from", "date_to"):
        if f.get(k) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f[k]):
            err(422, "invalid_parameter", f"'{k}' must be YYYY-MM-DD.")
    return f


def list_records(req):
    limit, offset = _int(req, "limit", 50, 1, 200), _int(req, "offset", 0, 0, 10**9)
    where, args = search.record_filter(_filters(req))
    total = db.one(f"SELECT COUNT(*) n FROM records r JOIN documents d ON d.id=r.document_id {'WHERE ' + where if where else ''}", args)["n"]
    return JSONResponse({"total": total, "records": _records(where, args, limit, offset)})


def get_record(req):
    return JSONResponse(store.load_record(req.path_params["id"]) or err(404, "not_found", "Record not found."))


def _clean_field(k, v):
    """Validates one corrected value; None clears the field."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    v = str(v).strip()
    if k in MONEY_FIELDS:
        n = parse_number(v)
        return money(n) if n is not None else err(422, "invalid_value", f"'{v[:40]}' is not a valid amount for {k}.")
    if k == "invoice_date":
        return parse_date(v, settings.day_first)[0] or err(422, "invalid_value", f"'{v[:40]}' is not a valid date.")
    if k == "currency":
        return v.upper() if re.fullmatch(r"[A-Za-z]{3}", v) else err(422, "invalid_value", "The currency must be a three-letter code.")
    return v if len(v) <= 200 else err(422, "invalid_value", f"{k} is too long.")


async def patch_record(req):
    try:
        body = await req.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        err(422, "invalid_body", "The body must be a JSON object.")
    return await run_in_threadpool(_patch, req.path_params["id"], body, req.state.actor)


def _patch(rid, body, actor):
    fields, items = body.get("fields") or {}, body.get("line_items")
    if not isinstance(fields, dict) or (items is not None and not isinstance(items, list)):
        err(422, "invalid_body", "'fields' must be an object and 'line_items' a list.")
    unknown = set(fields) - set(FIELDS)
    if unknown:
        err(422, "unknown_field", f"Unknown field: {', '.join(sorted(unknown))[:100]}.")
    fields = {k: _clean_field(k, v) for k, v in fields.items()}
    if items is not None:
        clean = []
        for i, it in enumerate(items[:2000], 1):
            if not isinstance(it, dict):
                err(422, "invalid_value", f"Line {i} must be an object.")
            row = {"description": (str(it.get("description") or "").strip()[:1000] or None), "confidence": 1, "page": it.get("page")}
            for k, fmt in (("quantity", qty), ("unit_price", money), ("amount", money)):
                raw = it.get(k)
                n = parse_number(raw if raw != "" else None)
                if raw not in (None, "") and n is None:
                    err(422, "invalid_value", f"Line {i}: '{str(raw)[:40]}' is not a valid {k.replace('_', ' ')}.")
                row[k] = fmt(n)
            clean.append(row)
        items = clean
    rec = store.load_record(rid) or err(404, "not_found", "Record not found.")
    new = dict(rec, fields=dict(rec["fields"]), line_items=rec["line_items"] if items is None else items)
    changes = {}
    for k, v in fields.items():
        old = rec["fields"][k]["value"] if rec["fields"][k] else None
        if v != old:
            changes[k] = {"from": old, "to": v}
        if v != old or (v is not None and "fields" in body):   # confirming an uncertain value also settles it
            new["fields"][k] = None if v is None else {"value": v, "confidence": 1, "source": "manual", "page": (rec["fields"][k] or {}).get("page"),
                                                       "evidence": (rec["fields"][k] or {}).get("evidence", "")}
    keyset = ("description", "quantity", "unit_price", "amount")
    if items is not None and [[i[k] for k in keyset] for i in items] != [[i[k] for k in keyset] for i in rec["line_items"]]:
        changes["line_items"] = {"from": [{k: i[k] for k in keyset} for i in rec["line_items"]], "to": [{k: i[k] for k in keyset} for i in items]}
    vec = search.embed([store.record_text(new)])[0]
    with db.tx() as c:
        r = c.execute("SELECT version, invoice_key, document_id FROM records WHERE id=?", (rid,)).fetchone() or err(404, "not_found", "Record not found.")
        if body.get("version") != r["version"]:
            err(409, "version_conflict", f"This record was changed by someone else (now version {r['version']}). Reload it and try again.")
        val = {k: (x["value"] if x else None) for k, x in new["fields"].items()}
        meta = {k: {a: b for a, b in x.items() if a != "value"} for k, x in new["fields"].items() if x}
        meta["_notes"] = [n for n in rec["notes"] if n[1] not in fields and not (items is not None and n[1] == "line_items")]
        meta["_items"] = [{"confidence": i.get("confidence"), "page": i.get("page")} for i in new["line_items"]]
        tot = parse_number(val["total"])
        c.execute(f"UPDATE records SET {', '.join(k + '=?' for k in FIELDS)}, invoice_key=?, supplier_key=?, total_num=?, meta=?, version=version+1, updated_at=? WHERE id=?",
                  (*[val[k] for k in FIELDS], invoice_key(val["invoice_number"]), name_key(val["supplier_name"]), float(tot) if tot is not None else None,
                   json.dumps(meta, ensure_ascii=False), time.time(), rid))
        if items is not None:
            store.save_items(c, rid, items)
        if changes:
            old = c.execute("SELECT MIN(id) FROM chunks WHERE record_id=?", (rid,)).fetchone()[0]
            page = c.execute("SELECT page_no FROM chunks WHERE id=?", (old,)).fetchone()
            c.execute("DELETE FROM chunks WHERE id=?", (old,))
            search.index_chunks(c, r["document_id"], [(rid, page[0] if page else None, store.record_text(new))], [vec])
            db.log(c, r["document_id"], "corrected", changes, rid, actor)
        store.revalidate(c, rid, approved=bool(body.get("approve")))
        if body.get("approve"):
            db.log(c, r["document_id"], "approved", {}, rid, actor)
        docs = {r["document_id"]}
        for k in {r["invoice_key"], invoice_key(val["invoice_number"])}:
            for s in store.siblings(c, k, {rid}):
                store.revalidate(c, s)
                docs.add(c.execute("SELECT document_id FROM records WHERE id=?", (s,)).fetchone()[0])
        for d in docs:
            store.refresh_document_status(c, d)
    return JSONResponse(store.load_record(rid))


def export_records(req):
    where, args = search.record_filter(_filters(req))
    # A leading = + - @ would be executed as a formula by spreadsheet software.
    safe = lambda v: "" if v is None else ("'" + str(v) if str(v)[:1] in "=+-@\t\r" and parse_number(v) is None else str(v))
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ("filename", "page_from", "invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total", "status")
    w.writerow(cols)
    for r in _records(where, args, 100_000, 0):
        w.writerow([safe(r[c]) for c in cols])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="invoices.csv"'})


# ---------------------------------------------------------------- search, cross-verification, stats
def do_search(req):
    q, mode = req.query_params.get("q", "").strip(), req.query_params.get("mode", "hybrid")
    if not q or len(q) > 500:
        err(422, "invalid_parameter", "'q' must have 1 to 500 characters.")
    if mode not in ("keyword", "semantic", "hybrid"):
        err(422, "invalid_parameter", "'mode' must be keyword, semantic or hybrid.")
    t = time.perf_counter()
    res = search.search(q, mode, _int(req, "limit", 20, 1, 100), _filters(req))
    return JSONResponse({"query": q, "mode": mode, "took_ms": round((time.perf_counter() - t) * 1000, 1), "results": res})


async def cross(req):
    try:
        b = await req.json()
        left, right, tol = b["left_id"], b["right_id"], str(b.get("tolerance", "0.01"))
    except (ValueError, KeyError, TypeError, AttributeError):
        err(422, "invalid_body", "Send left_id and right_id.")
    n = parse_number(tol)
    if n is None or n < 0:
        err(422, "invalid_body", "The tolerance must be zero or a positive number.")

    def run():
        for x in (left, right):
            d = doc_or_404(str(x))
            if d["status"] not in ("completed", "needs_review"):
                err(409, "not_ready", f"{d['filename']} has not been processed.")
        return crossverify.cross_verify(left, right, tol)
    return JSONResponse(await run_in_threadpool(run))


def stats(req):
    by = lambda sql: {r["k"]: r["n"] for r in db.rows(sql)}
    return JSONResponse({
        "documents": by("SELECT status k, COUNT(*) n FROM documents GROUP BY 1"),
        "records": by("SELECT status k, COUNT(*) n FROM records GROUP BY 1"),
        "issues": by("SELECT code k, COUNT(*) n FROM validation_issues WHERE severity<>'info' GROUP BY 1 ORDER BY n DESC"),
        "jobs": by("SELECT state k, COUNT(*) n FROM jobs WHERE state IN ('queued','running') GROUP BY 1"),
        "extractor": settings.extractor, "embedder": search.model_name()})


def health(req):
    try:
        db.one("SELECT 1 a")
        return JSONResponse({"status": "ok"})
    except Exception:
        return JSONResponse({"status": "unavailable"}, 503)


async def on_http_error(req, e):
    d = e.detail if isinstance(e.detail, dict) else {"code": "http_error", "message": str(e.detail)}
    return JSONResponse({"error": d}, e.status_code, headers=e.headers)


async def on_error(req, e):
    return JSONResponse({"error": {"code": "internal", "message": "Something went wrong on the server."}}, 500)


@asynccontextmanager
async def lifespan(app):
    if not settings.api_keys and not settings.auth_disabled:
        raise RuntimeError("Set DOCINT_API_KEYS (or run `python run.py`, which creates a key).")
    db.init()
    yield
    if _pool:
        _pool.shutdown(cancel_futures=True)


R = Route
routes = [
    R("/api/health", health), R("/api/stats", stats),
    R("/api/documents", upload, methods=["POST"]), R("/api/documents", list_documents, methods=["GET"]),
    R("/api/documents/{id}", get_document, methods=["GET"]), R("/api/documents/{id}", delete_document, methods=["DELETE"]),
    R("/api/documents/{id}/reprocess", reprocess, methods=["POST"]), R("/api/documents/{id}/file", get_file),
    R("/api/documents/{id}/pages/{n:int}", get_page), R("/api/documents/{id}/pages/{n:int}/image", get_page_image),
    R("/api/records", list_records), R("/api/records/export.csv", export_records),
    R("/api/records/{id:int}", get_record, methods=["GET"]), R("/api/records/{id:int}", patch_record, methods=["PATCH"]),
    R("/api/search", do_search), R("/api/cross-verify", cross, methods=["POST"]),
]
if (ROOT / "frontend" / "dist").exists():
    routes.append(Mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True)))
app = Guard(Starlette(routes=routes, lifespan=lifespan, exception_handlers={HTTPException: on_http_error, Exception: on_error}))
