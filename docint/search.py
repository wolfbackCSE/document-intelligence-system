"""Keyword search (SQLite FTS5) and vector search over the same chunks, fused by reciprocal rank."""
import re
import threading
import zlib

import numpy as np

from . import db
from .config import settings

DIM = 768
# Small domain lexicon for the offline embedder: words in a group share a feature. It gives useful recall for
# procurement vocabulary but is no substitute for a trained model; set DOCINT_EMBEDDER=openai for that.
CONCEPTS = """
laptop notebook computer pc workstation desktop macbook server hardware
monitor display screen projector
printer toner ink cartridge scanner copier
phone telephone mobile smartphone handset sim
internet broadband network router wifi switch ethernet cable connectivity
software license licence subscription saas cloud hosting app
chair desk table furniture sofa cabinet shelf seating
paper pen stationery notebook stapler folder envelope office
cleaning janitorial housekeeping detergent sanitation hygiene mop
travel flight airfare hotel taxi accommodation trip lodging
food catering lunch meal coffee snack beverage restaurant tea
fuel petrol diesel gasoline gas oil
vehicle car truck van fleet automobile tyre tire
freight shipping delivery courier logistics transport haulage postage
consulting advisory consultancy professional services audit legal
marketing advertising campaign branding promotion design
repair maintenance servicing fix installation spare
electricity power energy utility utilities water
medical medicine pharmaceutical hospital clinic surgical
construction cement brick steel timber building concrete
safety helmet gloves protective ppe goggles
training course workshop education seminar
rent lease rental tenancy
tax vat gst duty
supplier vendor seller merchant
customer client buyer purchaser
""".strip().splitlines()
LEX = {}
for gi, group in enumerate(CONCEPTS):
    for word in group.split():
        LEX.setdefault(word, []).append(gi)


def _stem(w):
    for s in ("ings", "ing", "ies", "es", "s"):
        if w.endswith(s) and len(w) - len(s) >= 3:
            return w[:-len(s)] + ("y" if s == "ies" else "")
    return w


def _concepts(w):
    return LEX.get(w) or LEX.get(w.rstrip("s")) or LEX.get(_stem(w)) or []


def _local(texts):
    out = np.zeros((len(texts), DIM), dtype=np.float32)
    for i, t in enumerate(texts):
        feats = {}
        for w in re.findall(r"[^\W_]+", t.lower())[:3000]:
            if len(w) < 2 or w in ("the", "and", "for", "of", "to", "in", "from", "with", "by", "on", "invoice"):
                continue
            s = _stem(w)
            feats[f"w:{s}"] = feats.get(f"w:{s}", 0) + 1
            for g in _concepts(w):
                feats[f"c:{g}"] = feats.get(f"c:{g}", 0) + 1.6
            if len(s) >= 4 and not s.isdigit():
                for k in range(len(s) - 2):
                    feats[f"g:{s[k:k + 3]}"] = feats.get(f"g:{s[k:k + 3]}", 0) + .25
        for name, v in feats.items():
            h = zlib.crc32(name.encode())
            out[i, h % DIM] += (1 if h >> 31 else -1) * (1 + np.log(v) if v > 1 else v)
    n = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.maximum(n, 1e-9)


def model_name():
    return "local-hash-v1" if settings.embedder == "local" else settings.embed_model


def embed(texts):
    if settings.embedder == "local":
        return _local(texts)
    import requests
    vecs = []
    for i in range(0, len(texts), 64):
        r = requests.post(settings.embed_base_url.rstrip("/") + "/embeddings", timeout=60,
                          headers={"Authorization": f"Bearer {settings.embed_api_key}"},
                          json={"model": settings.embed_model, "input": [t[:8000] for t in texts[i:i + 64]]})
        r.raise_for_status()
        vecs += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
    a = np.asarray(vecs, dtype=np.float32)
    return a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-9)


# ---------------------------------------------------------------- vector index (in memory, incremental)
class _Index:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.sig, self.ids, self.mat = None, np.zeros(0, np.int64), None

    def refresh(self):
        model = model_name()
        r = db.one("SELECT COUNT(*) n, COALESCE(MAX(id),0) m, COALESCE(SUM(id),0) s FROM chunks WHERE model=?", (model,))
        sig = (str(settings.db_path), model, r["n"], r["m"], r["s"])
        if sig == self.sig:
            return
        last = int(self.ids[-1]) if self.sig and self.sig[:2] == sig[:2] and len(self.ids) else 0
        new = db.connect().execute("SELECT id, embedding FROM chunks WHERE model=? AND id>? ORDER BY id", (model, last)).fetchall()
        if last and len(self.ids) + len(new) != r["n"]:      # something was deleted: rebuild
            new = db.connect().execute("SELECT id, embedding FROM chunks WHERE model=? ORDER BY id", (model,)).fetchall()
            last = 0
        ids = np.array([x[0] for x in new], np.int64)
        mat = np.frombuffer(b"".join(x[1] for x in new), np.float16).reshape(len(new), -1).astype(np.float32) if new else None
        if last and self.mat is not None:
            ids = np.concatenate([self.ids, ids])
            mat = self.mat if mat is None else np.vstack([self.mat, mat])
        self.ids, self.mat, self.sig = ids, mat, sig

    def query(self, vec, k):
        with self.lock:
            self.refresh()
            ids, mat = self.ids, self.mat
        if mat is None or not len(ids):
            return []
        s = mat @ vec
        top = np.argpartition(-s, min(k, len(s) - 1))[:k]
        top = top[np.argsort(-s[top])]
        return [(int(ids[i]), float(s[i])) for i in top]


INDEX = _Index()


def index_chunks(conn, document_id, chunks, vectors):
    """chunks: [(record_id | None, page_no, text)]"""
    conn.executemany("INSERT INTO chunks(document_id, record_id, page_no, text, embedding, model) VALUES (?,?,?,?,?,?)",
                     [(document_id, r, p, t, v.astype(np.float16).tobytes(), model_name()) for (r, p, t), v in zip(chunks, vectors)])


def _fts_query(q):
    toks = re.findall(r"[^\W_]+", q)
    return " ".join(f'"{t}"' for t in toks[:-1]) + (" " if len(toks) > 1 else "") + f'"{toks[-1]}"*' if toks else None


def search(q, mode="hybrid", limit=20, flt=None):
    where, args = record_filter(flt or {})
    scores, info = {}, {}
    K = 400
    if mode in ("keyword", "hybrid") and (fq := _fts_query(q)):
        hits = db.connect().execute(
            "SELECT rowid, snippet(chunks_fts, 0, '[[', ']]', ' … ', 18) s FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY rank LIMIT ?", (fq, K))
        for rank, h in enumerate(hits.fetchall()):
            scores[h[0]] = scores.get(h[0], 0) + 1 / (60 + rank)
            info[h[0]] = {"snippet": h[1], "matched": ["keyword"]}
    if mode in ("semantic", "hybrid"):
        floor = .12 if settings.embedder == "local" else .2
        for rank, (cid, s) in enumerate(INDEX.query(embed([q])[0], K)):
            if s < floor:
                break
            scores[cid] = scores.get(cid, 0) + 1 / (60 + rank)
            d = info.setdefault(cid, {"snippet": None, "matched": []})
            d["matched"].append("semantic")
            d["similarity"] = round(s, 3)
    out, seen = [], set()
    for cid in sorted(scores, key=lambda c: -scores[c]):
        r = db.one("SELECT c.id, c.document_id, c.record_id, c.page_no, c.text, d.filename, r.invoice_number, r.invoice_date, r.supplier_name, "
                   "r.customer_name, r.total, r.currency, r.status FROM chunks c JOIN documents d ON d.id=c.document_id "
                   f"LEFT JOIN records r ON r.id=c.record_id WHERE c.id=? {('AND ' + where) if where else ''}", (cid, *args))
        if not r:
            continue
        key = (r["document_id"], r["record_id"] or f"p{r['page_no']}")
        if key in seen:
            continue
        seen.add(key)
        text = r.pop("text")
        r.update(info[cid])
        r["snippet"] = r["snippet"] or re.sub(r"\s+", " ", text)[:180]
        r["score"] = round(scores[cid], 5)
        out.append(r)
        if len(out) >= limit:
            break
    return out


def record_filter(f):
    """Shared SQL filter on records r / documents d. Only whitelisted keys, always bound parameters."""
    w, a = [], []
    like = lambda s: "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    for k in ("supplier_name", "customer_name", "invoice_number"):
        if f.get(k):
            w.append(f"r.{k} LIKE ? ESCAPE '\\'")
            a.append(like(f[k]))
    if f.get("filename"):
        w.append("d.filename LIKE ? ESCAPE '\\'")
        a.append(like(f["filename"]))
    for k, col in (("status", "r.status"), ("currency", "r.currency"), ("document_id", "r.document_id"), ("record_type", "r.record_type")):
        if f.get(k):
            w.append(f"{col} = ?")
            a.append(f[k])
    for k, sql in (("date_from", "r.invoice_date >= ?"), ("date_to", "r.invoice_date <= ?"), ("min_total", "r.total_num >= ?"), ("max_total", "r.total_num <= ?")):
        if f.get(k) not in (None, ""):
            w.append(sql)
            a.append(f[k])
    if f.get("issue"):
        w.append("EXISTS (SELECT 1 FROM validation_issues v WHERE v.record_id=r.id AND v.code=?)")
        a.append(f["issue"])
    return " AND ".join(w), a
