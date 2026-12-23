# AI-Powered Document Intelligence System

Turns invoices in PDF, JPG, PNG, TIFF, XLSX, XLS and CSV files into validated, searchable data. It flags what a person should check and cross-checks PDFs against other PDFs or Excel ledgers.

## Start

Needs Python (tested with 3.13) and [Tesseract OCR](https://tesseract-ocr.github.io/tessdoc/Installation.html) on the PATH. Linux or macOS (on Windows, use WSL).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py
```
Open http://localhost:8000 and enter the API key printed in the terminal. The built interface is included, so Node.js is not required.

Demo files are in `samples/`. To make them again:
```bash
python eval/make_samples.py samples
```
Upload all of them, then cross-check `march_invoices.pdf` with `march_ledger.xlsx`.

## What is where

| Assignment | Code |
|---|---|
| 1 Document processing | `docint/reader.py` (PDF, OCR), `docint/sheets.py`, `docint/files.py` |
| 2 AI extraction | `docint/extract_rules.py`, `docint/extract_llm.py`, `docint/prompts.py` |
| 3 Validation, cross-verification | `docint/validate.py`, `docint/store.py` (duplicates), `docint/crossverify.py` |
| 4 API and background jobs | `docint/api.py`, `docint/jobs.py`, `docint/worker.py`, `docint/pipeline.py` |
| 5 Database and search | `docint/schema.sql`, `docint/search.py` |
| 6 Frontend | `frontend/src` (React) |
| 7 Tests and evaluation | `tests/`, `eval/` |

Documents: [architecture](docs/ARCHITECTURE.md), [database schema](docs/DATABASE.md), [API](docs/API.md), [evaluation](docs/EVALUATION.md), [prompts and AI disclosure](docs/AI_DISCLOSURE.md), [walkthrough video](docs/walkthrough.mp4), [test results](docs/test-results.txt).

## Configuration

See [`.env.example`](.env.example). To use an LLM when the rules are unsure:
```
DOCINT_EXTRACTOR=hybrid
DOCINT_LLM_API_KEY=...
```
This sends the document text to that provider.

## Tests

```bash
python -m pytest
```

## Rebuild the interface

```bash
cd frontend && npm install && npm run build
```

## Known limits

- Accuracy was measured on synthetic documents only; see the evaluation.
- LLM extraction and external embeddings were tested against a simulated service or not at all, never a live one.
- The default semantic search uses a small word list, not a trained model.
- Runs on one machine. PostgreSQL and several machines are described in the architecture but not built.
- The Dockerfile was not built or tested.
- API keys only: no user accounts or roles.
