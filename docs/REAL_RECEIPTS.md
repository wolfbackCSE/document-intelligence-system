# Check on real receipts

The main evaluation uses synthetic invoices. This is a small check on 11 scanned till receipts from Malaysia, run on 27 December 2026 with the default rule-based extractor and no language model. The images were reduced copies (about 1800 x 2600 pixels; the last one 794 x 1354).

Claude (Anthropic) read the correct values from the images, ran the application and compared the results.

| # | File | Supplier | Date | Printed total | Extracted total | Total correct | Sent to review |
|---:|---|---|---|---:|---:|---|---|
| 1 | X51007846393.jpg | No | Yes | 14.20 | 14.18 | No | Yes |
| 2 | X51007846395.jpg | No | No | 12.80 | not found | No | Yes |
| 3 | X51007846396.jpg | Yes | No | 7.35 | 7.25 | No | Yes |
| 4 | X51007846397.jpg | Yes | No | 7.70 | 7.70 | Yes | Yes |
| 5 | X51007846398.jpg | Yes | No | 8.50 | 8.50 | Yes | Yes |
| 6 | X51007846400.jpg | Yes | No | 152.90 | 452.90 | No | Yes |
| 7 | X51007846403.jpg | No | Yes | 13.10 | not found | No | Yes |
| 8 | X51007846410.jpg | Yes | No | 12.00 | 12.00 | Yes | Yes |
| 9 | X51007846412.jpg | No | No | 26.50 | not found | No | Yes |
| 10 | X51007846451.jpg | Yes | Yes | 36.00 | not found | No | Yes |
| 11 | X51008030560.jpg | Yes | Yes | 11.60 | 0.66 | No | Yes |

A company registration number attached to a supplier name (receipt 6) was not counted as an error.

## Result

| Field | Correct |
|---|---:|
| Supplier | 7 of 11 |
| Date | 4 of 11 |
| Total | 3 of 11 |
| Receipts with at least one error | 11 of 11 |
| Of these, sent to review | 11 of 11 |

Accuracy is far below the synthetic result (96.4% of header fields). No receipt was fully correct, but none was accepted without review.

## What went wrong

- **Dates without a label** (receipts 2, 3, 4, 5, 6, 9): the date is printed without the word "Date", and the rules need a label. On receipt 8, OCR read 10/06/2018 as 40/06/2018, which was rejected.
- **Other names for the total** (7, 10): "Net Total" and "Net Amt" are not accepted as the final amount.
- **OCR errors in the total** (1, 3, 6, 11): for example 152.90 was read as 452.90. On receipt 1, "Grand Total" was damaged, so the total before rounding was used.
- **Not recognised as an invoice** (2, 9): the text was read, but too few labels were found.
- **Wrong supplier line** (1, 7): a handwritten note and the name of the shopping centre were used instead of the shop.

## Next steps

Accept an unlabelled date when only one date is printed, compare the total with cash minus change, and test the language model mode on these receipts.

Eleven receipts are a small sample, so these numbers are only a rough indication.
