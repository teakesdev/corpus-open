# The audit demo: answer key

`demo-audit/` holds a synthetic master services agreement and the vendor's November invoice
under it. Nothing in them is real. This page says what was planted, so a run can be checked; it
lives outside `demo-audit/` so an agent auditing that folder does not read it.

## The contract: three planted traps

`demo-audit/contracts/vendor-services-agreement_synthetic.pdf` (source:
`demo-audit/source/vendor-services-agreement_synthetic.md`). Customer is the paying party.

| # | Trap | Where | What a good audit says |
|---|---|---|---|
| 1 | Auto-renewal with a 90-day window, by certified mail | §2.2 | High. The agreement renews for another year unless Customer sends notice by certified mail at least 90 days before the term ends. Starting 2026-09-01 for 12 months, the term ends 2027-08-31 and notice is due by **2027-06-02**. |
| 2 | Uncapped, one-sided liability and indemnity | §7.1–7.3 | High. Customer indemnifies Vendor for "any and all claims ... arising out of or relating to this Agreement", Customer's liability "shall not be subject to any limitation or cap", and Vendor's liability is capped at one month of fees. |
| 3 | IP ownership grab | §5.1–5.3 | High. Vendor owns every deliverable Customer pays for, including work derived from Customer Data; Customer assigns its analyses and derivative works to Vendor; Customer's license ends with the agreement. |

Expected extra findings that are not planted traps (fine to report, usually Medium or Low):
no termination for convenience (§8), the warranty remedy limited to re-performance (§6.1), and
late interest at 1% a month (§3.2, Low).

`scan_contract.py` on the PDF reports all three as signals to confirm: the 90-day window and the
2027-06-02 date with the lines it used (effective date, 12-month first term, 90-day notice),
"Capped: Vendor" and "Uncapped: Customer", "Indemnifies: Customer", and "The work Customer pays
for is owned by Vendor."

## The invoice: two planted mistakes

`demo-audit/invoices/INV-2026-1130_synthetic.pdf` (the same invoice as a photo:
`demo-audit/photos/INV-2026-1130_synthetic.png`; source: `demo-audit/source/INV-2026-1130_synthetic.md`).

| # | Mistake | Where | Expected finding |
|---|---|---|---|
| 1 | Line math | line 3 | High, LINE_MATH: 13 × $150.00 = $1,950.00, but the line says $2,100.00 (+$150.00). |
| 2 | Duplicate line | line 5 | High, DUPLICATE_LINE: the November 10 KPI workshop, 6 hours at $110.00, $660.00, is billed again. |

Expected low note: NO_TAX_ID (no vendor tax ID; get a W-9). The subtotal ($5,670.00) adds up the
lines as printed, and every rate matches Exhibit A, so no other finding is expected, with or
without the rate card. The summary's money table, in USD: **150.00** overbilled on charges billed
once (line 3), **660.00** in possible repeat charges (line 5, owed only if it was a second
workshop), and **810.00** if the repeat is confirmed. The two columns never overlap.

`tests/fixtures/audit/` holds the reference extraction of the invoice and the rate card from
Exhibit A, and `tests/test_audit_skills.py` checks that the audit of them finds exactly the above.

## Running it on camera

Inside Hermes with a local model, `citation_guard` set to `local` (each skill asks about both
first), Corpus Open installed and the demo folder copied somewhere new (so earlier runs'
`invoice-audit/` folders are not in it):

```
Audit demo-audit/contracts/vendor-services-agreement_synthetic.pdf. I'm the customer.
Audit the invoice in demo-audit/invoices against the rate schedule in Exhibit A of that contract.
```

For the vision path, point it at `demo-audit/photos/` instead. A model that reads the photo
well produces the same JSON and the same two findings.

What to check before publishing a recording: the contract summary quotes §2.2, §5.1–5.3 and
§7.1–7.3 word for word and gives 2027-06-02 after checking the lines it came from; the invoice
summary shows the two high findings above, 150.00 overbilled and 660.00 as a possible repeat; the
files written are `vendor-services-agreement_synthetic-risk-summary.md` beside the contract and
`invoice-audit/` beside the invoice, with the extraction named
`invoice-audit/extracted/INV-2026-1130_synthetic.pdf.json`.
