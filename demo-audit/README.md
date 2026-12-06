# Practice papers for the contract and invoice auditors

**Everything in this folder is synthetic. No name, address, account or number in it is real.**

- `contracts/vendor-services-agreement_synthetic.pdf`: a master services agreement between a
  made-up analytics vendor and a made-up studio, with a rate schedule in Exhibit A.
- `invoices/INV-2026-1130_synthetic.pdf`: the vendor's November invoice under that agreement.
- `photos/INV-2026-1130_synthetic.png`: the same invoice as a photo, for trying the vision path.
- `source/vendor-services-agreement_synthetic.md` and `source/INV-2026-1130_synthetic.md`: the
  Markdown the PDFs and the PNG were printed from.

Each paper is in its own folder, so auditing one folder reads one copy of each paper and not the
same invoice three times.

Each has planted mistakes. Try the skills on them before you trust them with real papers:

```
Audit the contract in demo-audit/contracts with the contract-auditor skill.
Audit the invoice in demo-audit/invoices against the contract's rate schedule with the invoice-auditor skill.
```

The answer key is in [`docs/audit-demo.md`](../docs/audit-demo.md), kept out of this folder so the
agent cannot read it while it audits. The PDFs and PNG were printed from the Markdown in `source/`
with a browser.
