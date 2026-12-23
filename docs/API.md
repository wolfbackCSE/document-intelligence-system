# REST API

Send the key as `X-API-Key`. Errors are `{"error": {"code", "message"}}`. Amounts are decimal strings.

| Method and path | Purpose |
|---|---|
| `POST /api/documents` | Upload, multipart field `files` (repeatable), optional `allow_duplicate=1`. 202 with a result per file |
| `GET /api/documents` | List. `status`, `ids`, `limit`, `offset` |
| `GET /api/documents/{id}` | Status, progress, pages, records, history |
| `DELETE /api/documents/{id}` | Delete the file and its data |
| `POST /api/documents/{id}/reprocess` | Process again, also after a failure. `force=true` if there are corrections |
| `GET /api/documents/{id}/file` | Original file |
| `GET /api/documents/{id}/pages/{n}` | Extracted text |
| `GET /api/documents/{id}/pages/{n}/image` | Page as JPEG |
| `GET /api/records` | Filter by `supplier_name`, `customer_name`, `invoice_number`, `status`, `currency`, `issue`, `date_from`, `date_to`, `min_total`, `max_total` |
| `GET /api/records/export.csv` | Same filters, as CSV |
| `GET /api/records/{id}` | Fields with confidence and evidence, line items, issues |
| `PATCH /api/records/{id}` | Correct: `{"version": 1, "fields": {"total": "110.00"}, "line_items": [...], "approve": true}`. 409 if someone else changed it |
| `GET /api/search` | `q`, `mode` = `hybrid`, `keyword` or `semantic`, plus the filters above |
| `POST /api/cross-verify` | `{"left_id", "right_id", "tolerance": "0.01"}` |
| `GET /api/stats`, `GET /api/health` | Counts; health needs no key |

```bash
curl -H "X-API-Key: $KEY" -F files=@invoice.pdf -F files=@ledger.xlsx http://localhost:8000/api/documents
```
A field in a record looks like this:
```json
"total": {"value": "3262.23", "confidence": 0.95, "page": 1, "evidence": "Total   €3,262.23", "source": "rules"}
```
