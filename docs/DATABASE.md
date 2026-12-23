# Database schema

Source of truth: [`docint/schema.sql`](../docint/schema.sql).

```mermaid
erDiagram
  documents ||--o{ pages : has
  documents ||--o{ records : contains
  documents ||--o{ jobs : "processed by"
  documents ||--o{ chunks : "indexed as"
  documents ||--o{ history : logs
  records ||--o{ line_items : has
  records ||--o{ validation_issues : has
  documents { text id PK
    text filename
    text kind
    text sha256
    text status
    int page_count
    int pages_done
    int run
    text error_code }
  pages { text document_id PK
    int page_no PK
    text method "text, ocr, sheet, failed"
    real ocr_conf
    text text
    blob layout }
  records { int id PK
    text document_id FK
    text record_type "invoice, register_row"
    text invoice_number
    text invoice_key "normalized for matching"
    text invoice_date
    text supplier_name
    text customer_name
    text currency
    text subtotal
    text tax
    text total
    text meta "confidence and evidence"
    text status
    int version }
  line_items { int record_id PK
    int position PK
    text description
    text quantity
    text unit_price
    text amount }
  validation_issues { int id PK
    int record_id FK
    text code
    text severity
    text field
    text message }
  jobs { int id PK
    text document_id FK
    text kind "ingest, pages, finalize"
    text state
    int attempts
    real lease_until }
  chunks { int id PK
    text document_id FK
    int record_id
    text text
    blob embedding }
  history { int id PK
    text document_id
    int record_id
    text actor
    text event
    text detail }
```
