import os
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
# tests never read the developer's .env or call a paid service
os.environ.update(DOCINT_AUTH_DISABLED="1", DOCINT_EXTRACTOR="rules", DOCINT_EMBEDDER="local", DOCINT_API_KEYS="")

import make_dataset as m  # noqa: E402
from docint import api, db, store, worker  # noqa: E402
from docint.config import reload_settings  # noqa: E402


@pytest.fixture
def rnd():
    return random.Random(5)


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Isolated database; `app.add(name, bytes)` uploads and processes synchronously."""
    monkeypatch.setenv("DOCINT_DATA_DIR", str(tmp_path / "data"))
    reload_settings()
    db.init()

    class App:
        def upload(self, name, data, dup=False):
            p = tmp_path / "up"
            p.write_bytes(data)
            with open(p, "rb") as f:
                return api._store_upload(f, name, "test", dup)

        def run(self):
            while worker.work_one("t"):
                pass

        def add(self, name, data, dup=False):
            r = self.upload(name, data, dup)
            assert r["accepted"], r
            self.run()
            return self.doc(r["id"])

        def doc(self, i):
            return db.one("SELECT * FROM documents WHERE id=?", (i,))

        def records(self, i):
            return [store.load_record(r["id"]) for r in db.rows("SELECT id FROM records WHERE document_id=? ORDER BY id", (i,))]
    yield App()
    monkeypatch.undo()
    reload_settings()


def values(rec):
    return {k: (v["value"] if v else None) for k, v in rec["fields"].items()}


def assert_matches(rec, gold, drop=()):
    got = values(rec)
    for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"):
        assert got[k] == (None if k in drop else gold[k]), k
    assert [(i["quantity"], i["unit_price"], i["amount"]) for i in rec["line_items"]] == \
           [(i["quantity"], i["unit_price"], i["amount"]) for i in gold["line_items"]]


@pytest.fixture
def inv(rnd):
    return m.make(rnd, 4)
