# Free-form SQL review

I tested four question sequences in a single Enterprise ERP session with the Manager role and `gemini-3.5-flash-lite`. The [recorded prompts, approved SQL and summaries](complex_cases.json) use only the seeded demo data. Run the questions in order within each sequence. The reporting date is 31 December 2025.

All 11 SQL proposals passed review on the first attempt without edits. I compared each returned row, its ordering and the stated figures to [independent Python calculations](complex_reference.py) over the source records. All 11 results matched. Ten live summaries were consistent with the results. One provider summary was unavailable, so the app displayed a local summary. The corresponding recorded answer is null.

| Sequence | Expected result | What to check in the SQL |
| --- | --- | --- |
| Q4 sales growth | North +78.91%, West +9.02%, South −14.53%, East −44.56% | Compare October through December in both years, using 2024 as the denominator. |
| Top two combined | ₹4,829,000 to ₹6,656,000, up 37.83% | Rank the regions before summing. Compute growth from combined totals. |
| Over 90 days past due | Malabar Systems ₹594,000, Aster Packaging ₹565,000, Deccan Components ₹531,000, eight invoices each | Use positive unpaid balances and a strict cutoff. |
| Share owed to those three | ₹1,690,000 of ₹3,489,000, or 48.44% | The denominator includes all qualifying suppliers. |
| Partially paid subset | 14 invoices with ₹679,000 remaining | Keep the original top three before filtering for prior payments. |
| Invoice reconciliation | IDs 14, 97 and 119 differ by −₹500, −₹500 and ₹156,000 | Aggregate line amounts per invoice. A left join retains missing lines. |
| Signed and absolute totals | ₹155,000 net and ₹157,000 absolute | Apply the absolute value before summing. |
| Exclude missing lines | −₹1,000 net and ₹1,000 absolute | Require matching line items. |
| Absolute difference over ₹1,000 | Zero invoices, ₹0 total and an undefined average | Preserve SQL NULL for the average. The local summary handled this case. |
| Orders of at least ₹100,000 | South leads with ₹20,816,000 over 115 orders | Apply the threshold before grouping. |
| “Only for 2024” | South leads with ₹11,177,000 over 59 orders | Keep the prior threshold, counts and sorting while changing the dates. |

## Reproduce offline

Run `uv run python -m evaluations.complex_reference` to print the independent results, then `uv run pytest -q tests/test_complex.py` to replay the captured queries through validation, approval and execution. The tests check the question and approved context sent to the model, all returned rows and the local summary fallback. They use recorded responses, so they consume no API quota. A fresh live run can produce different SQL or wording and requires a new review.
