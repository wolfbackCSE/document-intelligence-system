CREATE TABLE IF NOT EXISTS documents (
  id            TEXT PRIMARY KEY,
  filename      TEXT NOT NULL,
  kind          TEXT NOT NULL,              -- pdf | image | xlsx | xls | csv
  sha256        TEXT NOT NULL,
  size_bytes    INTEGER NOT NULL,
  status        TEXT NOT NULL,              -- queued | processing | completed | needs_review | failed
  page_count    INTEGER,
  pages_done    INTEGER NOT NULL DEFAULT 0,
  pages_failed  INTEGER NOT NULL DEFAULT 0,
  chunks_left   INTEGER NOT NULL DEFAULT 0, -- page jobs outstanding; 0 triggers finalize
  run           INTEGER NOT NULL DEFAULT 1, -- +1 on reprocess, so jobs of an old run are ignored
  error_code    TEXT,
  error         TEXT,
  created_at    REAL NOT NULL,
  started_at    REAL,
  finished_at   REAL
);
CREATE INDEX IF NOT EXISTS ix_documents_status ON documents(status, created_at);
CREATE INDEX IF NOT EXISTS ix_documents_sha ON documents(sha256);

CREATE TABLE IF NOT EXISTS pages (
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  page_no     INTEGER NOT NULL,             -- 1-based; for spreadsheets, the sheet number
  label       TEXT,                         -- sheet name
  method      TEXT NOT NULL,                -- text | ocr | sheet | failed
  ocr_conf    REAL,
  text        TEXT NOT NULL DEFAULT '',
  layout      BLOB,                         -- zlib JSON: words with boxes and confidence
  error       TEXT,
  ms          REAL,
  PRIMARY KEY (document_id, page_no)
);

CREATE TABLE IF NOT EXISTS records (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id    TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  record_type    TEXT NOT NULL,             -- invoice | register_row
  page_from      INTEGER, page_to INTEGER,
  invoice_number TEXT, invoice_key TEXT,    -- key = normalized for matching
  invoice_date   TEXT,
  supplier_name  TEXT, supplier_key TEXT,
  customer_name  TEXT,
  currency       TEXT,
  subtotal TEXT, tax TEXT, discount TEXT, shipping TEXT, total TEXT,  -- exact decimals as text
  total_num      REAL,                      -- for range filters only
  meta           TEXT NOT NULL DEFAULT '{}',-- per field: confidence, source, evidence, page
  status         TEXT NOT NULL,             -- valid | needs_review | approved
  version        INTEGER NOT NULL DEFAULT 1,-- optimistic locking for corrections
  updated_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_records_doc ON records(document_id);
CREATE INDEX IF NOT EXISTS ix_records_key ON records(invoice_key);
CREATE INDEX IF NOT EXISTS ix_records_status ON records(status);
CREATE INDEX IF NOT EXISTS ix_records_date ON records(invoice_date);

CREATE TABLE IF NOT EXISTS line_items (
  record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
  position  INTEGER NOT NULL,
  description TEXT, quantity TEXT, unit_price TEXT, amount TEXT,
  PRIMARY KEY (record_id, position)
);

CREATE TABLE IF NOT EXISTS validation_issues (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
  code TEXT NOT NULL, severity TEXT NOT NULL,  -- error | warning | info
  field TEXT, message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_issues_record ON validation_issues(record_id);

CREATE TABLE IF NOT EXISTS history (           -- append-only audit trail
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id TEXT NOT NULL, record_id INTEGER,
  at REAL NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_history_doc ON history(document_id, id);

CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  run INTEGER NOT NULL,
  kind TEXT NOT NULL,                          -- ingest | pages | finalize
  payload TEXT NOT NULL DEFAULT '{}',
  priority INTEGER NOT NULL DEFAULT 5,         -- lower runs first
  state TEXT NOT NULL DEFAULT 'queued',        -- queued | running | done | failed
  attempts INTEGER NOT NULL DEFAULT 0,
  run_after REAL NOT NULL DEFAULT 0,
  lease_until REAL, worker TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_pick ON jobs(state, priority, id);
CREATE INDEX IF NOT EXISTS ix_jobs_doc ON jobs(document_id);

CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  record_id INTEGER, page_no INTEGER,
  text TEXT NOT NULL, embedding BLOB NOT NULL, model TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(document_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content='chunks', content_rowid='id', tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
