# Invoice audit report format

The script writes two files in `invoice-audit/`. Show the person the summary,
then add the "Before you pay" list. Copy every number from the script's output.

## 1. `audit-summary.md` (written by the script; show it as is)

- A headline: invoices, line items, total billed, and counts of high, medium
  and low findings.
- Line-level overbilling found, when there is any (math errors, duplicate
  charges and rates above the contract, added up).
- A findings table: severity, invoice, where (line N, subtotal, tax, total or
  invoice), check code, printed value, expected value, difference, and what to
  do.
- Low notes, the invoices with no high or medium findings, and what was and was
  not checked.

## 2. `audit-ledger.csv` (written by the script)

One row per line item, plus `invoice`, `subtotal`, `tax` and `total` rows for
every invoice, so the file opens in any spreadsheet as a full ledger.

| Column | Meaning |
|---|---|
| file | the original invoice file |
| vendor, invoice_number, invoice_date | as printed |
| row | `invoice`, `line N`, `subtotal`, `tax` or `total` |
| description, quantity, unit_price | as printed (lines only) |
| printed_amount | the amount on the invoice |
| computed_amount | what the script computed (quantity × price, the sum of the lines, rate × base, the total) |
| difference | printed minus computed, when they differ |
| status | `OK` or `FLAG` |
| severity | the most serious finding on the row: High, Medium or Low |
| checks | check codes, separated by `;` |
| note | the findings in words |

## 3. "Before you pay" (you add this, after the summary)

At most three bullets, most serious first, each a concrete action with the
script's own numbers, for example:

- Hold $810.00 on INV-2026-1130 and ask the vendor to correct line 3
  (13 × $150.00 is $1,950.00, not $2,100.00) and to confirm line 5 is not a
  second charge for the November 10 workshop.
- Get a W-9 on file before paying.

End with one line: "Confirm each high finding against the original invoice
before acting on it. This is not accounting or tax advice."
