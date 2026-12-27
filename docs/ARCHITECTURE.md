# Architecture

```mermaid
flowchart TB
  UI[React interface] -->|HTTP, API key| API[REST API]
  API -->|store file, enqueue| DB[(Database: documents, jobs, records, search index)]
  API --> FS[(File storage)]
  subgraph Workers[Worker processes, one per CPU core]
    direction LR
    I[ingest: open, count pages, split] --> P[pages: 10 at a time, text layer or OCR]
    P --> F[finalize: split into invoices, extract, validate, index]
  end
  DB <-->|claim jobs with a lease| Workers
  FS --> Workers
  F -.->|only if enabled| LLM[LLM API]
  F -.->|only if enabled| EMB[Embedding API]
```

## Processing a file

1. **Upload.** Content is checked against the extension, hashed (an identical file is not stored twice) and saved under a random name.
2. **Ingest.** The page count is read and the document is split into jobs of 10 pages, which any worker can take.
3. **Pages.** A usable text layer is read directly (milliseconds). Otherwise the page is rendered at 200 dpi, cleaned (background division, deskew) and read by Tesseract. When confidence is low or the page's own arithmetic fails, extra OCR passes run and the reading with the fewest contradictions wins. A page that fails is recorded; the rest continue.
4. **Finalize.** Pages are grouped into invoices (number changes, "page 1 of n"), fields are extracted, rules are checked, and text and vectors are indexed in one transaction.

Spreadsheets skip step 3. Registers (a row per invoice), item tables (a row per line) and invoice forms are recognised.

## Decisions

| Decision | Reason | Trade-off |
|---|---|---|
| Rules first, LLM optional (`hybrid`) | Free, offline, about 50 digital pages per second, reproducible. The LLM is paid for only when the result is incomplete or inconsistent | Unusual layouts need the LLM |
| Grounding of LLM output | Any value not found in the document text is discarded and reported | A correct value that OCR misread is discarded too |
| Null rather than guess | The brief forbids inventing values. Nothing is calculated to fill a gap | More fields for reviewers |
| SQLite (WAL, FTS5) | Runs with no services to install; queue, data and index commit together | One machine, one writer at a time |
| Job queue in the database | Atomic claims, leases, retries with backoff, crash recovery, without Redis | Polling every 0.05 to 0.7 s |
| Vectors searched in memory with NumPy | Exact and fast enough up to roughly some hundred thousand chunks | Beyond that, use pgvector or Qdrant |
| Starlette | The base of FastAPI; already available where this was built | No generated OpenAPI page; see docs/API.md |
| Exact decimals as text | No floating-point cents | Clients parse strings |

## Scaling

Page jobs are independent, so throughput grows with worker processes. Later chunks of a large file have lower priority, so a 1000-page file does not block small uploads.
**To use several machines**, move to PostgreSQL (`FOR UPDATE SKIP LOCKED` in `jobs.claim`, `tsvector` and `pgvector` in `search.py`) and shared object storage. This step is designed for but **not implemented**.

## Security

- API keys compared in constant time; the server refuses to start without one. Failed attempts and requests are rate-limited.
- Limits on upload size, files, pages, pixels, rows and unpacked workbook size.
- Untrusted files are parsed only in separate processes that are killed on timeout.
- SQL uses bound parameters. CSV exports neutralise formulas. A content security policy blocks injected scripts.
- Document text is passed to the LLM as delimited data, and grounding limits what an injected instruction could change.
- Corrections use optimistic locking and an append-only history.

Not included: user accounts and roles (each key has full access), encryption at rest, malware scanning, TLS (put a reverse proxy in front).
