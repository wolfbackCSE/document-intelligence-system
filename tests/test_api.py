"""The real server and a real worker pool over HTTP."""
import os
import socket
import subprocess
import sys
import time

import pytest
import requests
from conftest import ROOT

import make_dataset as m
import random

KEY = "test-key"


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, DOCINT_DATA_DIR=str(tmp_path_factory.mktemp("d")), DOCINT_API_KEYS=KEY, DOCINT_AUTH_DISABLED="0", DOCINT_MAX_UPLOAD_MB="5")
    ps = [subprocess.Popen([sys.executable, "-m", *a], cwd=ROOT, env=env) for a in
          (["uvicorn", "docint.api:app", "--port", str(port), "--log-level", "warning"], ["docint.worker", "2"])]
    base = f"http://127.0.0.1:{port}/api"
    for _ in range(100):
        try:
            requests.get(base + "/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(.1)

    class C(requests.Session):
        def request(self, method, url, **kw):
            return super().request(method, base + url, **kw)

        def put_files(self, *files, **data):
            return self.post("/documents", files=[("files", f) for f in files], data=data)

        def wait(self, i):
            for _ in range(300):
                d = self.get(f"/documents/{i}").json()
                if d["status"] not in ("queued", "processing"):
                    return d
                time.sleep(.1)
            raise AssertionError("timeout")
    c = C()
    c.base, c.headers["X-API-Key"] = base, KEY
    yield c
    for p in ps:
        p.terminate()
        p.wait()


@pytest.fixture(scope="module")
def pdf():
    r = random.Random(9)
    v = m.make(r, 3)
    v["line_items"][0]["description"] = "Laptop stand aluminium"
    v["total"] = "1.00"
    return v, m.dev_a(v, r)[0]


@pytest.fixture(scope="module")
def doc(srv, pdf):
    r = srv.put_files(("bad total.pdf", pdf[1]))
    assert r.status_code == 202
    return srv.wait(r.json()["documents"][0]["id"])


def test_auth_and_headers(srv):
    r = requests.get(srv.base + "/documents")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    assert requests.get(srv.base + "/documents", headers={"X-API-Key": "nope"}).status_code == 401
    r = srv.get("/health")
    assert "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"


def test_upload_results_are_per_file(srv, pdf, doc):
    r = srv.put_files(("x.exe", b"MZ"), ("same.pdf", pdf[1]), ("../../evil.csv", b"Invoice No,Date,Supplier,Total\nQ-1,2026-01-02,=cmd() Ltd,5.00\n"))
    a, b, c = r.json()["documents"]
    assert a["error"]["code"] == "unsupported_type" and b["duplicate_of"] == doc["id"] and c["accepted"]
    assert "/" not in c["filename"]
    srv.wait(c["id"])
    csv = srv.get("/records/export.csv").text
    assert "'=cmd()" in csv                                    # formula injection is neutralised


def test_limits(srv):
    assert srv.put_files(("big.csv", b"a,b\n" * 1_600_000)).status_code == 413
    assert srv.post("/documents", json={}).status_code == 415
    assert srv.get("/documents?limit=abc").status_code == 422


def test_status_results_text_and_image(srv, pdf, doc):
    assert doc["status"] == "needs_review" and doc["progress"] == 1 and len(doc["records"]) == 1
    rec = srv.get(f"/records/{doc['records'][0]['id']}").json()
    assert rec["fields"]["invoice_number"]["value"] == pdf[0]["invoice_number"] and "total_mismatch" in [i["code"] for i in rec["issues"]]
    assert "Laptop stand" in srv.get(f"/documents/{doc['id']}/pages/1").json()["text"]
    assert srv.get(f"/documents/{doc['id']}/pages/1/image").content[:2] == b"\xff\xd8"
    assert srv.get(f"/documents/{doc['id']}/pages/9/image").status_code == 404
    assert srv.get(f"/documents/{doc['id']}/file").content == pdf[1]


def test_search(srv, doc):
    hit = lambda q, mode, **f: [r["document_id"] for r in srv.get("/search", params=dict(q=q, mode=mode, **f)).json()["results"]]
    assert doc["id"] in hit("laptop", "keyword") and doc["id"] not in hit("computer", "keyword")
    assert doc["id"] in hit("computer", "semantic")            # no shared word
    assert doc["id"] not in hit("laptop", "hybrid", min_total=1e6)
    assert srv.get("/search", params={"q": '" OR 1=1 --*('}).status_code == 200
    assert srv.get("/search").status_code == 422
    assert srv.get("/records", params={"supplier_name": "%"}).json()["total"] == 0


def test_correction_lifecycle(srv, pdf, doc):
    rid = doc["records"][0]["id"]
    rec = srv.get(f"/records/{rid}").json()
    good = f"{float(pdf[0]['subtotal']) + float(pdf[0]['tax']):.2f}"
    assert srv.patch(f"/records/{rid}", json={"version": rec["version"], "fields": {"total": "abc"}}).status_code == 422
    assert srv.patch(f"/records/{rid}", json={"version": rec["version"], "fields": {"hack": "1"}}).status_code == 422
    r = srv.patch(f"/records/{rid}", json={"version": rec["version"], "fields": {"total": good, "supplier_name": "Zebra Crossing Ltd"}}).json()
    assert r["status"] == "valid" and r["fields"]["total"]["source"] == "manual"
    stale = srv.patch(f"/records/{rid}", json={"version": rec["version"], "fields": {"total": "2"}})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"
    assert srv.get("/search", params={"q": "zebra", "mode": "keyword"}).json()["results"]          # index follows corrections
    assert srv.patch(f"/records/{rid}", json={"version": r["version"], "approve": True}).json()["status"] == "approved"
    h = [x for x in srv.get(f"/documents/{doc['id']}").json()["history"] if x["event"] == "corrected"]
    assert h[0]["detail"]["total"] == {"from": "1.00", "to": good} and h[0]["actor"].startswith("key-")
    assert srv.post(f"/documents/{doc['id']}/reprocess").json()["error"]["code"] == "has_corrections"
    assert srv.post(f"/documents/{doc['id']}/reprocess?force=true").status_code == 202
    assert srv.wait(doc["id"])["status"] == "needs_review"


def test_failed_job_can_be_reprocessed_and_deleted(srv):
    i = srv.put_files(("cut.pdf", b"%PDF-1.4 nothing")).json()["documents"][0]["id"]
    assert srv.wait(i)["error_code"] == "corrupted"
    assert srv.post(f"/documents/{i}/reprocess").status_code == 202
    assert srv.wait(i)["status"] == "failed"
    assert srv.post("/cross-verify", json={"left_id": i, "right_id": i}).status_code == 409
    assert srv.delete(f"/documents/{i}").status_code == 204 and srv.get(f"/documents/{i}").status_code == 404
