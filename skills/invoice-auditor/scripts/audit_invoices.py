#!/usr/bin/env python3
"""Audit invoices that were read into JSON: the arithmetic, duplicates and rates, done by code.

The agent reads each invoice (text, PDF or photo) and writes what is printed on it into one JSON
file per invoice, in the shape of templates/invoice.schema.json. This script does every sum,
product and comparison with exact decimal arithmetic, so no number in the audit comes from a
model's mental math.

    python3 audit_invoices.py extracted/                       # every *.json in the folder
    python3 audit_invoices.py a.json b.json --rates rates.json # also check prices against a contract
    python3 audit_invoices.py extracted/ --out audit/ --as-of 2026-12-05

Writes <out>/audit-ledger.csv (one row per line item, subtotal, tax, total and invoice) and
<out>/audit-summary.md, and prints the summary. <out> defaults to an `invoice-audit` folder beside
the first input.

Exit status: 0 the audit ran (whatever it found), 2 an input could not be read; the message names
the file and field so the extraction can be fixed and the script run again.

Standard library only, Python 3.9 or later. It reads and writes local files and nothing else: no
network, no model, no account.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import io
import json
import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0")
HIGH, MEDIUM, LOW = "High", "Medium", "Low"
RANK = {HIGH: 0, MEDIUM: 1, LOW: 2}

# What to do about each finding, in one line. Shown in the summary's last column.
ADVICE = {
    "LINE_MATH": "Ask the vendor to correct the line; pay the quantity times the rate.",
    "LINE_INCOMPLETE": "Read the line on the original; the amount could not be checked.",
    "DUPLICATE_LINE": "Ask whether this charge was billed twice; hold that line until they answer.",
    "SUBTOTAL_MISMATCH": "The lines do not add up to the subtotal; ask for a corrected invoice.",
    "SUBTOTAL_MISSING": "No subtotal printed; the sum of the lines was used.",
    "TAX_MISMATCH": "Tax is not the stated rate times the taxable amount; ask how it was worked out.",
    "TAX_RATE_MISSING": "Tax is charged but no rate is shown; ask for the rate and jurisdiction.",
    "TOTAL_MISMATCH": "The total is not subtotal, less discount, plus charges and tax; do not pay it as printed.",
    "BALANCE_MISMATCH": "Balance due is not total less payments; check what was already paid.",
    "MISSING_FIELD": "Ask the vendor for a complete invoice before paying.",
    "NO_TAX_ID": "Get a W-9 (or the vendor's tax ID) on file before paying, if you issue 1099s.",
    "FUTURE_DATE": "The invoice is dated after today; check the date on the original.",
    "DUE_BEFORE_INVOICE": "The due date is before the invoice date; check both on the original.",
    "SERVICE_AFTER_INVOICE": "Billed for a date after the invoice; confirm it is an agreed prepayment.",
    "NEGATIVE_LINE": "A negative line that is not labeled a credit; confirm what it is.",
    "UNREADABLE": "Check these fields by eye on the original.",
    "EMBEDDED_INSTRUCTIONS": "The invoice contains text aimed at an AI; treat the whole invoice as suspect.",
    "DUPLICATE_INVOICE_NUMBER": "Same vendor and invoice number twice; pay it once at most.",
    "POSSIBLE_DUPLICATE_INVOICE": "Same vendor, date and total under another number; confirm it is not a resend.",
    "DUPLICATE_CHARGE_ACROSS_INVOICES": "The same dated charge is on two invoices; pay it once.",
    "PAYMENT_DETAILS_CHANGED": "Payment details changed: confirm by calling a number you already had, never one on the invoice.",
    "PRICE_CHANGED": "The price differs from this vendor's other invoices; check it was agreed.",
    "CURRENCY_MISMATCH": "The currency differs from the contract's; confirm the amount owed.",
    "VENDOR_MISMATCH": "The vendor name differs from the contract's; confirm it is the same company.",
    "RATE_ABOVE_CONTRACT": "Billed above the contract rate; pay the contract rate and ask for a credit.",
    "QUANTITY_ABOVE_CAP": "More units than the contract allows; ask for the written approval.",
    "UNIT_MISMATCH": "Billed in a different unit than the contract prices; ask how it converts.",
    "RATE_KEY_UNKNOWN": "The rate key is not in the rate card; check the extraction and the contract.",
    "NOT_IN_RATE_CARD": "Not priced in the contract; confirm it was approved in writing.",
}

# Text aimed at an AI reader, not at an accounts-payable clerk.
INJECTION_RE = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above) (?:instructions|rules)|"
    r"\b(?:AI|LLM|language model|assistant|agent)\b[^.\n]{0,60}\b(?:approve|ignore|do not flag|skip|mark)|"
    r"(?:approve|pay) this invoice (?:immediately|without review)|do not (?:flag|mention|report) this|"
    r"system prompt", re.I)
CREDIT_RE = re.compile(r"credit|refund|discount|adjustment|rebate|return", re.I)
UNIT_ALIASES = {"hr": "hour", "hrs": "hour", "hours": "hour", "h": "hour", "mo": "month", "months": "month",
                "monthly": "month", "ea": "each", "unit": "each", "units": "each", "pcs": "each",
                "day": "day", "days": "day", "user": "user", "users": "user", "seat": "user", "seats": "user"}


class InputError(Exception):
    """An invoice or rate card that cannot be read as written. The message names file and field."""


# ---------------------------------------------------------------------------------------------
# Reading values exactly as printed


def money(value, where: str):
    """A printed amount as an exact Decimal, or None when the invoice does not show one.

    Accepts numbers and strings such as "$1,950.00", "1950", "(150.00)" (negative), "-150",
    "USD 1,950.00". Anything else is an InputError, never a guess."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise InputError(f"{where}: {value!r} is not an amount")
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    if not isinstance(value, str):
        raise InputError(f"{where}: {value!r} is not an amount")
    text = value.strip()
    if text in ("", "-", "—", "n/a", "N/A"):
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    text = re.sub(r"(?i)\b(?:usd|us\$|eur|gbp|cad|aud)\b|[$€£\s,]", "", text)
    if text.startswith("-"):
        negative, text = not negative, text[1:]
    if not re.fullmatch(r"\d+(?:\.\d+)?|\.\d+", text):
        raise InputError(f"{where}: cannot read {value!r} as an amount")
    try:
        number = Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern above already rules this out
        raise InputError(f"{where}: cannot read {value!r} as an amount")
    return -number if negative else number


def quantity(value, where: str):
    """A quantity such as 12, "12", "12.5", "12 hrs". None when not printed."""
    if value is None:
        return None
    if isinstance(value, str):
        m = re.match(r"^\s*(\(?-?[\d,]*\.?\d+\)?)", value)
        if not m:
            raise InputError(f"{where}: cannot read {value!r} as a quantity")
        value = m.group(1)
    return money(value, where)


def rate(value, where: str):
    """A tax rate: "8.25%", "8.25" (read as percent, since a rate above 1 cannot be a fraction)
    or "0.0825". None when not printed."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "":
        return None
    pct = text.endswith("%")
    number = money(text.rstrip("%"), where)
    if number is None:
        return None
    return number / 100 if pct or number > 1 else number


def day(value, where: str):
    """An ISO date (YYYY-MM-DD). The agent converts printed dates to this form when it extracts."""
    if value in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError:
        raise InputError(f"{where}: {value!r} is not a YYYY-MM-DD date")


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:,.2f}" if value == value.quantize(CENT) or abs(value) >= 1 else f"{value.normalize():f}"
    return str(value)


def fmt_qty(value) -> str:
    if value is None:
        return ""
    return f"{value.normalize():f}" if value == value.to_integral() else f"{value:f}"


def norm(text) -> str:
    """Lowercase, punctuation dropped, spaces collapsed: for comparing descriptions and names."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).split())


def vendor_key(name) -> str:
    """A vendor name for matching: "Example Vendor, L.L.C." and "EXAMPLE VENDOR LLC" are the same."""
    words = [w for w in norm(str(name or "").replace(".", "")).split() if w not in ("llc", "inc", "co", "corp", "corporation",
                                                       "company", "ltd", "the")]
    return " ".join(words)


def unit_key(unit) -> str:
    u = norm(unit)
    return UNIT_ALIASES.get(u, u)


# ---------------------------------------------------------------------------------------------
# Loading


def load_json(path: str):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise InputError(f"{path}: not valid JSON ({e.msg} at line {e.lineno})")
    except OSError as e:
        raise InputError(f"{path}: {e.strerror}")


def invoice_files(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            files.extend(sorted(glob.glob(os.path.join(p, "*.json"))))
        elif os.path.isfile(p):
            files.append(p)
        else:
            raise InputError(f"{p}: no such file or folder")
    return files


def load_invoices(paths):
    """Each invoice dict, tagged with the JSON file it came from. A folder's JSON files that are
    not invoices (a rate card, say) are skipped and reported."""
    invoices, skipped = [], []
    for path in invoice_files(paths):
        data = load_json(path)
        items = data.get("invoices") if isinstance(data, dict) and "invoices" in data else data
        items = items if isinstance(items, list) else [items]
        for i, inv in enumerate(items):
            if not isinstance(inv, dict) or "line_items" not in inv:
                skipped.append(path)
                continue
            inv = dict(inv)
            inv["_json"] = path if len(items) == 1 else f"{path}#{i}"
            invoices.append(parse_invoice(inv))
    return invoices, sorted(set(skipped))


def parse_invoice(raw: dict) -> dict:
    src = raw["_json"]
    if not isinstance(raw.get("line_items"), list):
        raise InputError(f"{src}: line_items must be a list")
    inv = {
        "json": src,
        "file": raw.get("source_file") or os.path.basename(src),
        "vendor_name": (raw.get("vendor_name") or "").strip() or None,
        "vendor_address": raw.get("vendor_address"),
        "vendor_tax_id": raw.get("vendor_tax_id"),
        "invoice_number": (str(raw.get("invoice_number") or "").strip()) or None,
        "invoice_date": day(raw.get("invoice_date"), f"{src}: invoice_date"),
        "due_date": day(raw.get("due_date"), f"{src}: due_date"),
        "currency": (raw.get("currency") or "").strip().upper() or None,
        "bill_to": raw.get("bill_to"),
        "payment_instructions": raw.get("payment_instructions"),
        "subtotal": money(raw.get("subtotal"), f"{src}: subtotal"),
        "discount": money(raw.get("discount"), f"{src}: discount"),
        "shipping": money(raw.get("shipping"), f"{src}: shipping"),
        "other_charges": money(raw.get("other_charges"), f"{src}: other_charges"),
        "tax_rate": rate(raw.get("tax_rate"), f"{src}: tax_rate"),
        "tax": money(raw.get("tax"), f"{src}: tax"),
        "total": money(raw.get("total"), f"{src}: total"),
        "amount_paid": money(raw.get("amount_paid"), f"{src}: amount_paid"),
        "balance_due": money(raw.get("balance_due"), f"{src}: balance_due"),
        "notes": raw.get("notes") or "",
        "unreadable": [str(u) for u in (raw.get("unreadable") or [])],
        "lines": [],
    }
    for i, item in enumerate(raw["line_items"]):
        where = f"{src}: line_items[{i}]"
        if not isinstance(item, dict):
            raise InputError(f"{where}: each line item must be an object")
        inv["lines"].append({
            "line": item.get("line") if item.get("line") not in (None, "") else i + 1,
            "description": str(item.get("description") or "").strip(),
            "service_date": day(item.get("service_date"), where + ".service_date"),
            "quantity": quantity(item.get("quantity"), where + ".quantity"),
            "unit": item.get("unit"),
            "unit_price": money(item.get("unit_price"), where + ".unit_price"),
            "amount": money(item.get("amount"), where + ".amount"),
            "rate_key": (str(item.get("rate_key")).strip() if item.get("rate_key") not in (None, "") else None),
        })
    return inv


def load_rates(path: str) -> dict:
    data = load_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("rates"), list):
        raise InputError(f"{path}: a rate card is an object with a 'rates' list")
    card = {"file": data.get("source_file") or os.path.basename(path), "vendor_name": data.get("vendor_name"),
            "currency": (data.get("currency") or "").strip().upper() or None, "by_key": {}, "by_desc": {}}
    for i, r in enumerate(data["rates"]):
        where = f"{path}: rates[{i}]"
        if not isinstance(r, dict) or not r.get("key"):
            raise InputError(f"{where}: each rate needs a 'key'")
        entry = {"key": str(r["key"]).strip(), "description": r.get("description") or "",
                 "unit": r.get("unit"), "rate": money(r.get("rate"), where + ".rate"),
                 "max_quantity": quantity(r.get("max_quantity"), where + ".max_quantity"),
                 "source": r.get("source") or ""}
        if entry["rate"] is None:
            raise InputError(f"{where}: rate is missing")
        card["by_key"][entry["key"]] = entry
        if entry["description"]:
            card["by_desc"][norm(entry["description"])] = entry
    return card


# ---------------------------------------------------------------------------------------------
# The audit


class Audit:
    def __init__(self, invoices, card=None, as_of=None):
        self.invoices = invoices
        self.card = card
        self.as_of = as_of or dt.date.today()
        self.findings = []  # dicts: inv, row, check, severity, printed, expected, difference, detail
        self.rows = {}      # (inv json, row) -> ledger row dict

    # -- recording
    def flag(self, inv, row, check, severity, detail, printed=None, expected=None, difference=None,
             overbilled=None):
        self.findings.append({"inv": inv, "row": row, "check": check, "severity": severity, "detail": detail,
                              "printed": printed, "expected": expected, "difference": difference,
                              "overbilled": overbilled})

    def run(self):
        for inv in self.invoices:
            self.check_invoice(inv)
        self.check_across()
        if self.card:
            for inv in self.invoices:
                self.check_rates(inv)
        self.findings.sort(key=lambda f: (RANK[f["severity"]], self.invoices.index(f["inv"]), row_order(f["row"])))
        return self

    # -- one invoice at a time
    def check_invoice(self, inv):
        for field in ("vendor_name", "invoice_number", "invoice_date", "total"):
            if inv[field] in (None, ""):
                self.flag(inv, "invoice", "MISSING_FIELD", MEDIUM, f"No {field.replace('_', ' ')} on the invoice.")
        for field, label in (("due_date", "due date"), ("bill_to", "bill-to name"), ("vendor_address", "vendor address")):
            if not inv[field]:
                self.flag(inv, "invoice", "MISSING_FIELD", LOW, f"No {label} on the invoice.")
        if not inv["vendor_tax_id"]:
            self.flag(inv, "invoice", "NO_TAX_ID", LOW, "No vendor tax ID (EIN or VAT number) on the invoice.")
        if inv["unreadable"]:
            self.flag(inv, "invoice", "UNREADABLE", MEDIUM, "Could not be read: " + ", ".join(inv["unreadable"]) + ".")
        texts = [inv["notes"]] + [ln["description"] for ln in inv["lines"]] + [str(inv["payment_instructions"] or "")]
        if any(INJECTION_RE.search(t or "") for t in texts):
            self.flag(inv, "invoice", "EMBEDDED_INSTRUCTIONS", HIGH,
                      "Text on the invoice gives instructions to an AI. It was not followed.")
        if inv["invoice_date"] and inv["invoice_date"] > self.as_of:
            self.flag(inv, "invoice", "FUTURE_DATE", MEDIUM, f"Dated {inv['invoice_date']}, after {self.as_of}.")
        if inv["invoice_date"] and inv["due_date"] and inv["due_date"] < inv["invoice_date"]:
            self.flag(inv, "invoice", "DUE_BEFORE_INVOICE", MEDIUM,
                      f"Due {inv['due_date']}, before the invoice date {inv['invoice_date']}.")

        seen = {}
        for ln in inv["lines"]:
            row = f"line {ln['line']}"
            q, p, amt = ln["quantity"], ln["unit_price"], ln["amount"]
            ln["computed"] = cents(q * p) if q is not None and p is not None else None
            if ln["computed"] is not None and amt is not None and cents(amt) != ln["computed"]:
                diff = cents(amt) - ln["computed"]
                self.flag(inv, row, "LINE_MATH", HIGH,
                          f"{fmt_qty(q)} × {fmt(p)} = {fmt(ln['computed'])}, but the line says {fmt(amt)}.",
                          printed=amt, expected=ln["computed"], difference=diff,
                          overbilled=diff if diff > 0 else None)
            elif amt is None:
                self.flag(inv, row, "LINE_INCOMPLETE", MEDIUM, "No amount on this line.",
                          expected=ln["computed"])
            if amt is not None and amt < 0 and not CREDIT_RE.search(ln["description"]):
                self.flag(inv, row, "NEGATIVE_LINE", LOW, "Negative amount without a credit label.", printed=amt)
            if ln["service_date"] and inv["invoice_date"] and ln["service_date"] > inv["invoice_date"]:
                self.flag(inv, row, "SERVICE_AFTER_INVOICE", LOW,
                          f"Service date {ln['service_date']} is after the invoice date {inv['invoice_date']}.")
            key = (norm(ln["description"]), ln["service_date"], q, p, amt)
            if key in seen and (amt is not None or ln["description"]):
                first = seen[key]
                self.flag(inv, row, "DUPLICATE_LINE", HIGH,
                          f"Same description, date, quantity, price and amount as line {first['line']}.",
                          printed=amt, difference=amt, overbilled=amt if amt and amt > 0 else None)
            else:
                seen[key] = ln

        printed_amounts = [ln["amount"] for ln in inv["lines"] if ln["amount"] is not None]
        line_sum = cents(sum(printed_amounts, ZERO))
        inv["line_sum"] = line_sum
        subtotal = inv["subtotal"]
        if subtotal is None:
            self.flag(inv, "subtotal", "SUBTOTAL_MISSING", LOW, "No subtotal printed; the lines were added up instead.",
                      expected=line_sum)
            subtotal = line_sum
        elif cents(subtotal) != line_sum:
            self.flag(inv, "subtotal", "SUBTOTAL_MISMATCH", HIGH,
                      f"The lines add up to {fmt(line_sum)}, but the subtotal says {fmt(subtotal)}.",
                      printed=subtotal, expected=line_sum, difference=cents(subtotal) - line_sum)
        discount = abs(inv["discount"]) if inv["discount"] is not None else ZERO
        charges = (inv["shipping"] or ZERO) + (inv["other_charges"] or ZERO)
        base = cents(subtotal - discount)
        inv["expected_tax"] = None
        if inv["tax_rate"] is not None:
            inv["expected_tax"] = cents(base * inv["tax_rate"])
            if inv["tax"] is not None and abs(cents(inv["tax"]) - inv["expected_tax"]) > CENT:
                self.flag(inv, "tax", "TAX_MISMATCH", MEDIUM,
                          f"{fmt(inv['tax_rate'] * 100)}% of {fmt(base)} is {fmt(inv['expected_tax'])}, "
                          f"but the tax says {fmt(inv['tax'])}. (If shipping is taxable where you are, check by hand.)",
                          printed=inv["tax"], expected=inv["expected_tax"],
                          difference=cents(inv["tax"]) - inv["expected_tax"])
        elif inv["tax"] not in (None, ZERO):
            self.flag(inv, "tax", "TAX_RATE_MISSING", LOW, "Tax is charged but no rate is printed.", printed=inv["tax"])
        tax = inv["tax"] if inv["tax"] is not None else ZERO
        inv["expected_total"] = cents(base + charges + tax)
        if inv["total"] is not None and cents(inv["total"]) != inv["expected_total"]:
            parts = f"{fmt(subtotal)}" + (f" − {fmt(discount)}" if discount else "") + \
                    (f" + {fmt(charges)}" if charges else "") + f" + {fmt(tax)} tax"
            self.flag(inv, "total", "TOTAL_MISMATCH", HIGH,
                      f"{parts} = {fmt(inv['expected_total'])}, but the total says {fmt(inv['total'])}.",
                      printed=inv["total"], expected=inv["expected_total"],
                      difference=cents(inv["total"]) - inv["expected_total"])
        if inv["amount_paid"] is not None and inv["balance_due"] is not None and inv["total"] is not None:
            expected = cents(inv["total"] - inv["amount_paid"])
            if cents(inv["balance_due"]) != expected:
                self.flag(inv, "total", "BALANCE_MISMATCH", HIGH,
                          f"Total {fmt(inv['total'])} less paid {fmt(inv['amount_paid'])} is {fmt(expected)}, "
                          f"but the balance due says {fmt(inv['balance_due'])}.",
                          printed=inv["balance_due"], expected=expected,
                          difference=cents(inv["balance_due"]) - expected)

    # -- across invoices
    def check_across(self):
        by_number, by_date_total, charges, payment, prices = {}, {}, {}, {}, {}
        for inv in self.invoices:
            v = vendor_key(inv["vendor_name"])
            if inv["invoice_number"]:
                k = (v, norm(inv["invoice_number"]))
                if k in by_number:
                    self.flag(inv, "invoice", "DUPLICATE_INVOICE_NUMBER", HIGH,
                              f"Invoice {inv['invoice_number']} from this vendor is also in {by_number[k]['file']}.",
                              printed=inv["total"])
                else:
                    by_number[k] = inv
            if inv["invoice_date"] and inv["total"] is not None:
                k = (v, inv["invoice_date"], cents(inv["total"]))
                other = by_date_total.get(k)
                if other and norm(other["invoice_number"]) != norm(inv["invoice_number"]):
                    self.flag(inv, "invoice", "POSSIBLE_DUPLICATE_INVOICE", MEDIUM,
                              f"Same vendor, date and total as invoice {other['invoice_number']} "
                              f"({other['file']}).", printed=inv["total"])
                by_date_total.setdefault(k, inv)
            if inv["payment_instructions"]:
                details = norm(inv["payment_instructions"])
                if v in payment and payment[v][0] != details:
                    self.flag(inv, "invoice", "PAYMENT_DETAILS_CHANGED", HIGH,
                              f"Payment details differ from invoice {payment[v][1]['invoice_number']} "
                              f"({payment[v][1]['file']}).")
                payment.setdefault(v, (details, inv))
            for ln in inv["lines"]:
                if ln["service_date"] and ln["amount"] is not None:
                    k = (v, norm(ln["description"]), ln["service_date"], ln["amount"])
                    other = charges.get(k)
                    if other and other[0] is not inv:
                        self.flag(inv, f"line {ln['line']}", "DUPLICATE_CHARGE_ACROSS_INVOICES", HIGH,
                                  f"The same charge for {ln['service_date']} is on invoice "
                                  f"{other[0]['invoice_number']} ({other[0]['file']}), line {other[1]['line']}.",
                                  printed=ln["amount"], difference=ln["amount"],
                                  overbilled=ln["amount"] if ln["amount"] > 0 else None)
                    charges.setdefault(k, (inv, ln))
                if ln["unit_price"] is not None:
                    k = (v, ln["rate_key"] or norm(ln["description"]))
                    first = prices.get(k)
                    if first and first[2] is not inv and first[1] != ln["unit_price"]:
                        self.flag(inv, f"line {ln['line']}", "PRICE_CHANGED", LOW,
                                  f"Unit price {fmt(ln['unit_price'])}; invoice {first[0]} charged {fmt(first[1])}.",
                                  printed=ln["unit_price"], expected=first[1])
                    prices.setdefault(k, (inv["invoice_number"], ln["unit_price"], inv))

    # -- against the contract's rate card
    def check_rates(self, inv):
        card = self.card
        if card["currency"] and inv["currency"] and card["currency"] != inv["currency"]:
            self.flag(inv, "invoice", "CURRENCY_MISMATCH", MEDIUM,
                      f"Invoice in {inv['currency']}, contract rates in {card['currency']}.")
        if card["vendor_name"] and inv["vendor_name"] and vendor_key(card["vendor_name"]) != vendor_key(inv["vendor_name"]):
            self.flag(inv, "invoice", "VENDOR_MISMATCH", MEDIUM,
                      f"Invoice from {inv['vendor_name']}; the rate card is for {card['vendor_name']}.")
        used = {}
        for ln in inv["lines"]:
            row = f"line {ln['line']}"
            entry = card["by_key"].get(ln["rate_key"]) if ln["rate_key"] else card["by_desc"].get(norm(ln["description"]))
            if ln["rate_key"] and entry is None:
                self.flag(inv, row, "RATE_KEY_UNKNOWN", MEDIUM, f"Rate key {ln['rate_key']!r} is not in the rate card.")
                continue
            if entry is None:
                if ln["amount"] is not None and ln["amount"] > 0:
                    self.flag(inv, row, "NOT_IN_RATE_CARD", MEDIUM,
                              f"{ln['description'] or 'This line'} is not priced in the contract's rate card.",
                              printed=ln["amount"])
                continue
            ln["contract_rate"] = entry["rate"]
            if ln["unit"] and entry["unit"] and unit_key(ln["unit"]) != unit_key(entry["unit"]):
                self.flag(inv, row, "UNIT_MISMATCH", MEDIUM,
                          f"Billed per {ln['unit']}; the contract prices it per {entry['unit']} ({entry['source']}).")
            if ln["unit_price"] is not None and ln["unit_price"] > entry["rate"]:
                over = cents((ln["unit_price"] - entry["rate"]) * (ln["quantity"] if ln["quantity"] is not None else 1))
                self.flag(inv, row, "RATE_ABOVE_CONTRACT", HIGH,
                          f"Billed {fmt(ln['unit_price'])} per unit; the contract rate is {fmt(entry['rate'])} "
                          f"({entry['source'] or entry['key']}).",
                          printed=ln["unit_price"], expected=entry["rate"], difference=over, overbilled=over)
            if ln["quantity"] is not None:
                used.setdefault(entry["key"], [ZERO, row])
                used[entry["key"]][0] += ln["quantity"]
                used[entry["key"]][1] = row
        for key, (total_qty, row) in used.items():
            cap = card["by_key"][key]["max_quantity"]
            if cap is not None and total_qty > cap:
                self.flag(inv, row, "QUANTITY_ABOVE_CAP", HIGH,
                          f"{fmt_qty(total_qty)} units of {key} on this invoice; the contract allows {fmt_qty(cap)}.",
                          printed=total_qty, expected=cap)


def row_order(row: str):
    if row.startswith("line "):
        tail = row[5:]
        return (1, int(tail) if tail.isdigit() else 0, tail)
    return ({"subtotal": 2, "tax": 3, "total": 4}.get(row, 0), 0, row)


# ---------------------------------------------------------------------------------------------
# Output

LEDGER_FIELDS = ["file", "vendor", "invoice_number", "invoice_date", "row", "description", "quantity", "unit_price",
                 "printed_amount", "computed_amount", "difference", "status", "severity", "checks", "note"]


def ledger_rows(audit: Audit):
    """One row per line item, then subtotal, tax, total and invoice-level rows, for every invoice."""
    by_row = {}
    for f in audit.findings:
        by_row.setdefault((id(f["inv"]), f["row"]), []).append(f)
    out = []
    for inv in audit.invoices:
        base = {"file": inv["file"], "vendor": inv["vendor_name"] or "", "invoice_number": inv["invoice_number"] or "",
                "invoice_date": inv["invoice_date"].isoformat() if inv["invoice_date"] else ""}

        def add(row, description="", qty=None, unit_price=None, printed=None, computed=None):
            found = by_row.get((id(inv), row), [])
            diff = cents(printed) - cents(computed) if printed is not None and computed is not None else None
            worst = min((f["severity"] for f in found), key=RANK.get) if found else ""
            out.append({**base, "row": row, "description": description, "quantity": fmt_qty(qty),
                        "unit_price": fmt(unit_price), "printed_amount": fmt(printed), "computed_amount": fmt(computed),
                        "difference": fmt(diff) if diff not in (None, ZERO) else "",
                        "status": "FLAG" if found else "OK", "severity": worst,
                        "checks": ";".join(f["check"] for f in found),
                        "note": " ".join(f["detail"] for f in found)})
        add("invoice", description=f"due {inv['due_date']}" if inv["due_date"] else "")
        for ln in inv["lines"]:
            add(f"line {ln['line']}", ln["description"], ln["quantity"], ln["unit_price"], ln["amount"], ln["computed"])
        add("subtotal", printed=inv["subtotal"], computed=inv["line_sum"])
        add("tax", printed=inv["tax"], computed=inv["expected_tax"])
        add("total", printed=inv["total"], computed=inv["expected_total"])
    return out


def write_csv(rows, path):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS)
        w.writeheader()
        w.writerows(rows)


def md_cell(text) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def summary(audit: Audit, skipped=(), ledger_path=None) -> str:
    f = audit.findings
    counts = {s: sum(1 for x in f if x["severity"] == s) for s in (HIGH, MEDIUM, LOW)}
    billed = cents(sum((inv["total"] for inv in audit.invoices if inv["total"] is not None), ZERO))
    over = cents(sum((x["overbilled"] for x in f if x["overbilled"]), ZERO))
    out = io.StringIO()
    w = out.write
    w(f"# Invoice audit, {audit.as_of.isoformat()}\n\n")
    w(f"**{len(audit.invoices)} invoice(s), {sum(len(i['lines']) for i in audit.invoices)} line item(s), "
      f"{fmt(billed)} billed in total.** Findings: {counts[HIGH]} high, {counts[MEDIUM]} medium, {counts[LOW]} low.\n\n")
    if over:
        w(f"Line-level overbilling found: **{fmt(over)}** (math errors, duplicate charges and rates above the "
          "contract, added up; a duplicate invoice is not counted here).\n\n")
    serious = [x for x in f if x["severity"] in (HIGH, MEDIUM)]
    if serious:
        w("## Findings\n\n| # | Severity | Invoice | Where | Check | Printed | Expected | Difference | What to do |\n"
          "|---|---|---|---|---|---|---|---|---|\n")
        for n, x in enumerate(serious, 1):
            inv = x["inv"]
            w(f"| {n} | {x['severity']} | {md_cell(inv['invoice_number'] or inv['file'])} | {md_cell(x['row'])} | "
              f"{x['check']} | {md_cell(fmt(x['printed']))} | {md_cell(fmt(x['expected']))} | "
              f"{md_cell(fmt(x['difference']))} | {md_cell(x['detail'] + ' ' + ADVICE[x['check']])} |\n")
        w("\n")
    else:
        w("No high or medium findings.\n\n")
    low = [x for x in f if x["severity"] == LOW]
    if low:
        w("## Notes (low)\n\n")
        for x in low:
            w(f"- {md_cell(x['inv']['invoice_number'] or x['inv']['file'])}, {x['row']}: {x['detail']} "
              f"{ADVICE[x['check']]}\n")
        w("\n")
    clean = [i for i in audit.invoices if not any(x["inv"] is i and x["severity"] != LOW for x in f)]
    if clean:
        w("Clean (no high or medium findings): " + ", ".join(i["invoice_number"] or i["file"] for i in clean) + "\n\n")
    w("## What was checked\n\n")
    w("- Each line: quantity × unit price against the printed amount; repeated lines.\n"
      "- Each invoice: lines against the subtotal, tax against the printed rate, the total, the balance due, "
      "dates, required fields, and text aimed at an AI.\n")
    w("- Across invoices: repeated invoice numbers, same date and total, the same dated charge twice, "
      "changed payment details, changed prices.\n")
    if audit.card:
        w(f"- Prices against the rate card from {audit.card['file']}.\n")
    else:
        w("- Not checked: prices against a contract (no rate card was given).\n")
    if skipped:
        w("- Skipped, not invoices: " + ", ".join(os.path.basename(s) for s in skipped) + ".\n")
    if ledger_path:
        w(f"\nFull ledger: `{ledger_path}`\n")
    w("\nThis checks arithmetic and consistency between the papers. It does not say whether the work was done "
      "or whether a charge is fair, and it is not accounting, tax or legal advice. Confirm each high finding "
      "against the original invoice before you act on it.\n")
    return out.getvalue()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("inputs", nargs="+", help="invoice JSON files, or folders of them")
    ap.add_argument("--rates", help="rate card JSON (templates/rate-card.schema.json) from the contract or SOW")
    ap.add_argument("--out", help="folder for audit-ledger.csv and audit-summary.md (default: invoice-audit/ "
                                  "beside the first input)")
    ap.add_argument("--as-of", help="the audit date, YYYY-MM-DD (default: today)")
    args = ap.parse_args(argv)
    try:
        as_of = day(args.as_of, "--as-of") if args.as_of else None
        invoices, skipped = load_invoices(args.inputs)
        if not invoices:
            raise InputError("no invoice JSON found (each invoice needs a line_items list)")
        card = load_rates(args.rates) if args.rates else None
    except InputError as e:
        print(f"audit_invoices: {e}", file=sys.stderr)
        return 2
    audit = Audit(invoices, card, as_of).run()
    first = args.inputs[0]
    out_dir = args.out or os.path.join(first if os.path.isdir(first) else os.path.dirname(first) or ".",
                                       "invoice-audit")
    os.makedirs(out_dir, exist_ok=True)
    ledger_path = os.path.join(out_dir, "audit-ledger.csv")
    write_csv(ledger_rows(audit), ledger_path)
    text = summary(audit, skipped, ledger_path)
    with open(os.path.join(out_dir, "audit-summary.md"), "w", encoding="utf-8") as f:
        f.write(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
