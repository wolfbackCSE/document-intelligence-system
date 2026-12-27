# Evaluation report

Measured on 23 December 2026 by running files through the real queue and worker processes. Machine: 2 CPU cores, 7 GB RAM, no GPU, no LLM (`DOCINT_EXTRACTOR=rules`). Raw output is in [`eval/results`](../eval/results).

## Read this first

**All documents in this report are synthetic**, made by [`eval/make_dataset.py`](../eval/make_dataset.py). No public dataset could be downloaded where this was built. Real invoices vary more, so expect lower accuracy until the system is measured, and tuned, on real files. The evaluator accepts any folder with a `labels.json`.

A first check on 11 real receipts confirms this: the total was right on 3 of 11 in the first run. See [REAL_RECEIPTS.md](REAL_RECEIPTS.md).

- **dev** layouts were used while writing the rules.
- **holdout** layouts have different wording, positions, date and number formats. The *first run* is the fairest number: nothing had been tuned on them. Three general faults it exposed were then fixed, and the *after fixes* column uses newly generated documents of the same layouts.
- **scan** simulates an office scanner. **poor** simulates a bad photo or fax: 140 dpi, tilted up to 3 degrees, uneven light, noise, strong JPEG compression.

## Accuracy

145 files and 375 invoices per run. A field counts only if it is exactly right.

| Header fields correct | Holdout, first run | Holdout, after fixes |
|---|---:|---:|
| Digital PDF | 96.8% | 100.0% |
| Scan | 96.5% | 96.5% |
| Poor scan | 64.2% | 69.7% |
| XLSX and CSV | 100.0% | 100.0% |
| **All** | **95.5%** | **96.4%** |

| After fixes | Digital | Scan | Poor scan |
|---|---:|---:|---:|
| Invoice number | 100% | 80.0% | 55.0% |
| Invoice date | 100% | 100% | 70.0% |
| Supplier | 100% | 100% | 77.5% |
| Customer | 100% | 100% | 60.0% |
| Currency | 100% | 95.0% | 50.0% |
| Subtotal | 100% | 100% | 77.5% |
| Tax | 100% | 100% | 86.5% |
| Total | 100% | 97.5% | 82.5% |
| Line items found (quantity, price and amount all exact) | 100% | 99.7% | 66.8% |

Most scan errors in invoice numbers are the letter/digit confusions I/1 and O/0.

## Does it know when it is wrong?

| | Holdout, first run | Holdout, after fixes | 1000-page scan |
|---|---:|---:|---:|
| Wrong records sent to review | 57 of 59 | 48 of 48 | 33 of 38 |
| Correct records passed without review | 303 of 314 | 309 of 325 | 734 of 962 |
| Values returned for fields not on the page | 0 of 19 | 0 of 16 | 0 of 109 |

So a small share of wrong records can still pass unnoticed: 5 of 1000 in the large scan. A check for one cause (an invoice number split by OCR) was added after that run, which was not repeated.

## Volume

| One 1000-page PDF, 1000 invoices | Time | Pages per second | Header fields | Line items |
|---|---:|---:|---:|---:|
| Digital | 19 s | 52 | 100% | 100% |
| Scanned (150 dpi) | 6 min 51 s | 2.4 | 99.7% | 99.0% |

This scan scores above the holdout scans because its layouts are mostly development ones and its invoice numbers avoid confusable letters. In the holdout run the median file took 32 s and the slowest 5% over 127 s, including waiting behind the other files uploaded at once.

## Success and failure

| | Result |
|---|---:|
| Valid files processed (success rate) | 100% (145 of 145) |
| Valid files failed (failure rate) | 0% |
| Deliberately damaged files that failed cleanly with a reason | 18 of 18 |

"Processed" means the pipeline finished, not that every value is right. In the holdout run, 2 of 375 invoices (both poor scans) were not recognised as invoices; their documents were marked for review.

## Not measured

LLM extraction, a trained embedding model, search relevance, handwriting, languages other than English, and more than one machine.

## Reproduce

```bash
python eval/make_dataset.py /tmp/holdout --split holdout --per-layout 10 --seed 2026   # first run: --seed 77
python eval/evaluate.py /tmp/holdout
python eval/make_samples.py /tmp/big --big-pages 1000            # add --scanned for the scan
python eval/evaluate.py /tmp/big
```
