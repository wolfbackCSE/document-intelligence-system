# Check on real receipts

The main evaluation uses synthetic invoices. This is a small check on 11 scanned till receipts from Malaysia, run on 27 December 2026 with the default rule-based extractor and no language model. The images were reduced copies (about 1800 x 2600 pixels; the last one 794 x 1354).

Claude (Anthropic) read the correct values from the images, ran the application and compared the results.

## Result

| | First run | After fixes |
|---|---:|---:|
| Supplier correct | 7 of 11 | 9 of 11 |
| Date correct | 4 of 11 | 9 of 11 |
| Total correct | 3 of 11 | 10 of 11 |
| All three correct | 0 of 11 | 7 of 11 |
| Receipts with an error that were sent to review | 11 of 11 | 4 of 4 |

**The first run is the fairer number.** The fixes were made by looking at these same receipts, so the second column shows that the faults were repaired, not how well the system does on receipts it has never seen. Expect a result between the two on new receipts.

All 11 receipts still go to review after the fixes, including the 7 with these fields right, because the scans are hard to read and some other fields are missing.

## Details after the fixes

| # | File | Supplier | Date | Printed total | Extracted total |
|---:|---|---|---|---:|---:|
| 1 | X51007846393.jpg | Yes | Yes | 14.20 | 14.20 |
| 2 | X51007846395.jpg | Yes | Yes | 12.80 | 12.80 |
| 3 | X51007846396.jpg | Yes | Yes | 7.35 | 7.35 |
| 4 | X51007846397.jpg | Yes | Yes | 7.70 | 7.70 |
| 5 | X51007846398.jpg | Yes | Yes | 8.50 | 8.50 |
| 6 | X51007846400.jpg | Yes | Yes | 152.90 | **452.90** |
| 7 | X51007846403.jpg | **No** | Yes | 13.10 | 13.10 |
| 8 | X51007846410.jpg | Yes | **No** | 12.00 | 12.00 |
| 9 | X51007846412.jpg | **No** | **No** | 26.50 | 26.50 |
| 10 | X51007846451.jpg | Yes | Yes | 36.00 | 36.00 |
| 11 | X51008030560.jpg | Yes | Yes | 11.60 | 11.60 |

## What was fixed

- **Date without a label.** If a document has exactly one date, it is offered with low confidence, so a person confirms it.
- **Choosing the total.** If a printed total equals cash minus change, it wins. This also covers "Net Total" and "Net Amt". The total of the tax table is ignored.
- **Supplier.** Handwritten notes are skipped, and company registration numbers are removed.
- **Registration numbers** are no longer read as tax amounts.

The synthetic holdout result did not get worse (96.4% before, 96.5% after).

## What is still wrong

- Receipt 6: OCR reads 152.90 as 452.90.
- Receipt 7: the shop name is printed in a style OCR cannot read, so the shopping centre is used.
- Receipt 8: OCR reads 10/06/2018 as 40/06/2018, so the date stays empty.
- Receipt 9: faded print. The company name and the date are misread.

Eleven receipts are a small sample, so these numbers are only a rough indication.
