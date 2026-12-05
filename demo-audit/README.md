# Practice papers for the contract and invoice auditors

**Everything in this folder is synthetic. No name, address, account or number in it is real.**

- `contracts/vendor-services-agreement_synthetic.md` (and `.pdf`): a master services agreement
  between a made-up analytics vendor and a made-up studio, with a rate schedule in Exhibit A.
- `invoices/INV-2026-1130_synthetic.md` (and `.pdf`, and `.png` for trying the vision path): the
  vendor's November invoice under that agreement.

Each has planted mistakes. Try the skills on them before you trust them with real papers:

```
Audit the contract in demo-audit/contracts with the contract-auditor skill.
Audit the invoice in demo-audit/invoices against the contract's rate schedule with the invoice-auditor skill.
```

The answer key is in [`docs/audit-demo.md`](../docs/audit-demo.md), kept out of this folder so the
agent cannot read it while it audits. The Markdown files are the source; the PDFs and PNG were
printed from them with a browser.
