"""Export a brief-checked Markdown draft to formbook's input for one court's template.

formbook (https://github.com/davidawad/formbook, David Awad and contributors, GNU GPL v3.0) is an
open collection of court-filing templates written in Typst. A template reads one Markdown file with
a YAML front matter (case number, caption, title, signature block) and renders a PDF laid out the
way that court's rules ask. formbook's templates are machine-checked against filed examples; none
has been reviewed by a lawyer yet, and they do not check arguments or citations.

Corpus Open does not bundle or copy any formbook file: this module only writes the Markdown file a
template reads, and names the command that renders it with a formbook checkout the person has. The
export runs brief check first and refuses a draft with blocking findings, so only a draft whose
cites and quotations are tied to the case folder goes on to be formatted.

What the export changes in the body, and nothing else:
  - drops HTML comments and fact tags ({fact:a_x}, <!-- fact:a_x -->), which would print as text;
  - takes a lone first "# " heading as the document's title and moves the other headings up a level
    (formbook prints the title itself, and "# " is a section heading there);
  - renumbers footnotes 1, 2, 3 in order of first use (formbook needs numeric labels);
  - escapes a star page ("at *3" becomes "at \\*3"), so Markdown does not read it as emphasis;
  - puts in italics the case name in front of each full case cite that is not in italics yet, as
    L.U.Civ.R. 7(b)(5)(C) asks (case names in italics or underlined). Short forms ("Iqbal, 556 U.S.
    at 679"), signals and "Id." are left as written, and the report says how many were italicized.
It refuses what the templates cannot print: tables, images, raw HTML, code blocks, and headings
deeper than the template sets. Stdlib only. Nothing is sent anywhere; the case folder is only read.
"""
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from . import briefcheck

FORMBOOK_URL = "https://github.com/davidawad/formbook"
CREDIT = (f"Court formatting by formbook ({FORMBOOK_URL}), David Awad and contributors, GPL-3.0. "
          "Its templates are machine-checked, not reviewed by a lawyer, and do not check arguments or cites.")


@dataclass(frozen=True)
class Template:
    alias: str  # CourtListener court id, formbook's court alias
    doctype: str
    folder: str  # the doc-type folder in a formbook checkout
    court: str
    heading_levels: int  # how many heading levels the template sets
    signature_keys: tuple  # signature fields the template refuses to render without
    rule_note: str


TEMPLATES = {
    ("mssd", "motion-brief"): Template(
        alias="mssd", doctype="motion-brief",
        folder="courts/fifth-circuit/mississippi/federal/southern-district/motion-brief",
        court="U.S. District Court for the Southern District of Mississippi",
        heading_levels=3,
        signature_keys=("signer", "bar_no", "firm", "address", "telephone", "fax", "email"),
        rule_note=("A memorandum brief supporting a motion (L.U.Civ.R. 7(b)); the motion itself is a separate "
                   "filing this template does not make. No table of contents or authorities: the local rules "
                   "do not require them for a memorandum. formbook checks the 35-page limit of L.U.Civ.R. "
                   "7(b)(5) when it renders."),
    ),
}

CAPTION_KEYS = {"case_number", "division", "parties", "brief_title", "signature", "certificate", "pro_se"}
SIGNATURE_KEYS = {"date", "signer", "bar_no", "firm", "address", "telephone", "fax", "email"}
CERTIFICATE_KEYS = {"date", "signer", "bar_no", "text"}
PRO_SE_BAR_NO = "Pro Se"

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
FACT_RE = re.compile(r"\{fact:[\w-]+\}")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FOOTNOTE_RE = re.compile(r"\[\^([^\]\s]+)\]")
STAR_PAGE_RE = re.compile(r"(?<=[\s(])\*(?=\d+(?:\s*[-–]\s*\*?\d+)?(?![\d*]))")
HTML_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
IMAGE_RE = re.compile(r"!\[[^\]]*\]\(")
TABLE_RE = re.compile(r"^\s*\|.*\|\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


class ExportRefused(ValueError):
    """The export was refused. The message says why and what to do instead."""


@dataclass
class Export:
    text: str
    template: Template
    brief_summary: str
    unchecked: int
    italicized: list = field(default_factory=list)  # case names put in italics
    notes: list = field(default_factory=list)  # what a person should look at before rendering

    def render_command(self, out_path: str, pdf_path: str | None = None) -> str:
        pdf = pdf_path or os.path.splitext(out_path)[0] + ".pdf"
        return f"just render-filing {self.template.folder} {out_path} {pdf}"


def template_for(alias: str, doctype: str) -> Template:
    t = TEMPLATES.get((alias, doctype))
    if t is None:
        have = ", ".join(f"{a} {d}" for a, d in sorted(TEMPLATES))
        raise ExportRefused(f"no export for court {alias!r}, document {doctype!r} yet; supported: {have}")
    return t


# --------------------------------------------------------------------------
# Caption file
# --------------------------------------------------------------------------
def caption_skeleton(conn, template: Template) -> dict:
    """A caption file to fill in, with the case's plaintiffs and defendants from the store when it has them."""
    parties = []
    for role, label in (("plaintiff", "PLAINTIFF"), ("defendant", "DEFENDANT")):
        names = [r["name"].upper() for r in conn.execute(
            "SELECT name FROM parties WHERE role = ? ORDER BY name", (role,))]
        parties.append({"names": names or [f"{label} NAME"],
                        "designation": label + ("S" if len(names) > 1 else "")})
    return {
        "case_number": "3:26-cv-00000-XXX-XXX",
        "division": "Northern",
        "parties": parties,
        "brief_title": "MEMORANDUM BRIEF IN SUPPORT OF ...",
        "pro_se": True,
        "signature": {"date": "1st day of January, 2027", "signer": "Your Name",
                      "address": ["Street address", "City, MS 00000"], "telephone": "(000) 000-0000",
                      "fax": "None", "email": "you@example.com"},
        "certificate": {"date": "January 1, 2027",
                        "text": "I hereby certify that on January 1, 2027, I mailed a copy of the foregoing by United States mail to ..."},
    }


PLACEHOLDERS = {"3:26-cv-00000-XXX-XXX", "PLAINTIFF NAME", "DEFENDANT NAME", "MEMORANDUM BRIEF IN SUPPORT OF ...",
                "1st day of January, 2027", "Your Name", "Street address", "City, MS 00000", "(000) 000-0000",
                "you@example.com", "January 1, 2027", "I hereby certify that on January 1, 2027, I mailed a copy of the foregoing by United States mail to ..."}


def _placeholders(v, path="") -> list:
    """Fields still holding the text `formbook caption` wrote, so a skeleton is never exported as filled in."""
    if isinstance(v, dict):
        return [p for k, x in v.items() for p in _placeholders(x, f"{path}.{k}" if path else k)]
    if isinstance(v, list):
        return [p for i, x in enumerate(v, 1) for p in _placeholders(x, f"{path}[{i}]")]
    return [path] if isinstance(v, str) and v in PLACEHOLDERS else []


def load_caption(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise ExportRefused(f"no caption file at {path}; `formbook caption` writes one to fill in") from None
    except ValueError as e:
        raise ExportRefused(f"the caption file is not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ExportRefused("the caption file must hold one JSON object")
    return data


def _one_line(v) -> bool:
    return isinstance(v, str) and v.strip() != "" and "\n" not in v and "\r" not in v


def _lines(v) -> bool:
    return isinstance(v, list) and len(v) > 0 and all(_one_line(x) for x in v)


def check_caption(cap: dict, template: Template, title_from_draft: str | None) -> tuple[dict, list]:
    """The front matter the template reads, from the caption file. Raises ExportRefused listing every problem."""
    problems, notes = [], []
    for p in _placeholders(cap):
        problems.append(f"{p}: still the example text from `formbook caption`; put in the real value")
    for k in sorted(set(cap) - CAPTION_KEYS):
        problems.append(f"unknown field {k!r} (fields: {', '.join(sorted(CAPTION_KEYS))})")
    if not _one_line(cap.get("case_number")):
        problems.append("case_number: the civil action number, one line")
    if "division" in cap and not _one_line(cap["division"]):
        problems.append("division: one line, or leave it out")
    parties = cap.get("parties")
    if not isinstance(parties, list) or len(parties) < 2:
        problems.append("parties: at least two, each {\"names\": [...], \"designation\": \"PLAINTIFF\"}")
        parties = []
    for i, p in enumerate(parties, 1):
        if not isinstance(p, dict) or set(p) - {"names", "designation"} or not _lines(p.get("names")) \
                or not _one_line(p.get("designation")):
            problems.append(f"parties[{i}]: needs \"names\" (a list of lines) and \"designation\" (one line)")
    title = cap.get("brief_title")
    if title is None and title_from_draft:
        title = title_from_draft
        notes.append(f"title taken from the draft's first heading: {title}")
    if not _one_line(title):
        problems.append("brief_title: one line (or start the draft with a single \"# \" title heading)")

    pro_se = cap.get("pro_se", False)
    if not isinstance(pro_se, bool):
        problems.append("pro_se: true or false")
        pro_se = False
    sig = cap.get("signature")
    if not isinstance(sig, dict):
        problems.append("signature: an object with " + ", ".join(template.signature_keys))
        sig = {}
    sig = dict(sig)
    for k in sorted(set(sig) - SIGNATURE_KEYS):
        problems.append(f"signature.{k}: unknown field")
    if pro_se:
        if "bar_no" not in sig:
            sig["bar_no"] = PRO_SE_BAR_NO
        if "firm" not in sig:
            sig["firm"] = ""
        notes.append("pro se: L.U.Civ.R. 11(a) asks a party without a lawyer for name, address, telephone, fax "
                     "and e-mail, and no bar number; the block reads \"<NAME>, PRO SE\" in its place. In S.D. "
                     "Miss. a pro se party files on paper, not through ECF (Administrative Procedures, March 2025, "
                     "1.E and 6.A.3), so sign the printed page by hand: the template prints \"s/ <name>\", the "
                     "electronic-filing form. The certificate of service should say how you served each party "
                     "(for example by U.S. mail), not that the clerk's ECF system sent notice.")
    for k in template.signature_keys:
        v = sig.get(k)
        if k == "address":
            if not _lines(v):
                problems.append("signature.address: a list of lines")
        elif k == "firm" and pro_se:
            if not isinstance(v, str) or "\n" in v:
                problems.append("signature.firm: one line, or leave it out")
        elif not _one_line(v):
            problems.append(f"signature.{k}: one line" + (" (\"None\" if you have none)" if k == "fax" else ""))
    if "date" in sig and not _one_line(sig["date"]):
        problems.append("signature.date: one line, as it should read after \"Respectfully submitted, this the\"")

    cert = cap.get("certificate")
    if cert is not None:
        if not isinstance(cert, dict):
            problems.append("certificate: an object with date and text, or leave it out")
            cert = None
        else:
            cert = dict(cert)
            for k in sorted(set(cert) - CERTIFICATE_KEYS):
                problems.append(f"certificate.{k}: unknown field")
            cert.setdefault("signer", sig.get("signer"))
            cert.setdefault("bar_no", sig.get("bar_no"))
            for k in ("date", "signer", "bar_no", "text"):
                if not _one_line(cert.get(k)):
                    problems.append(f"certificate.{k}: one line")
    else:
        notes.append("no certificate of service: add \"certificate\" to the caption file if the court needs one")
    if problems:
        raise ExportRefused("the caption file is not complete:\n  - " + "\n  - ".join(problems))

    meta = {"case_number": cap["case_number"]}
    if "division" in cap:
        meta["division"] = cap["division"]
    meta["caption"] = {"parties": [{"names": p["names"], "designation": p["designation"]} for p in parties]}
    meta["brief_title"] = title
    meta["signature"] = {k: sig[k] for k in ("date", "signer", "bar_no", "firm", "address", "telephone", "fax",
                                             "email") if k in sig}
    if cert is not None:
        meta["certificate"] = {k: cert[k] for k in ("date", "signer", "bar_no", "text")}
    return meta, notes


# --------------------------------------------------------------------------
# Body
# --------------------------------------------------------------------------
def _title_and_levels(lines: list[str]) -> tuple[str | None, int]:
    """(title, shift): a lone first level-1 heading is the title, and every other heading moves up one level."""
    first = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    level1 = [i for i, ln in enumerate(lines) if (m := HEADING_RE.match(ln)) and len(m.group(1)) == 1]
    if first is not None and level1 == [first]:
        return HEADING_RE.match(lines[first]).group(2), 1
    return None, 0


def _italicize(line: str, done: list) -> str:
    """Put in italics the case name in front of each full case cite in one line of body text."""
    hits = [h for h in briefcheck.scan_authorities(line) if h[5] == "case"]
    out, pos = [], 0
    for _key, _disp, _pin, start, _end, _kind, _extra in hits:
        before = line[:start].rstrip()
        if not before.endswith(","):
            continue
        name = briefcheck._case_name(line[:start])
        if " v. " not in f" {name} " and not name.startswith("In re "):
            continue
        stem = before[:-1].rstrip()
        if not stem.endswith(name):
            continue  # the name is spread over formatting the scanner normalized; leave it as written
        a = len(stem) - len(name)
        if a < pos or stem[a - 1:a] in ("*", "_") or "*" in name or "_" in name:
            continue  # already in italics, or overlaps the last change
        out.append(line[pos:a] + "*" + name + "*")
        pos = len(stem)
        done.append(name)
    out.append(line[pos:])
    return "".join(out)


def convert_body(text: str, template: Template) -> tuple[str, str | None, list, list]:
    """(body, title, italicized names, notes). Raises ExportRefused for what the template cannot print."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = COMMENT_RE.sub("", text)
    text = FACT_RE.sub("", text)
    lines = text.split("\n")
    problems, notes, italicized = [], [], []
    for n, ln in enumerate(lines, 1):
        if FENCE_RE.match(ln):
            problems.append(f"line {n}: a code block (the template prints prose only)")
        elif TABLE_RE.match(ln):
            problems.append(f"line {n}: a table (the template has no tables; write it as prose or a list)")
        if IMAGE_RE.search(ln):
            problems.append(f"line {n}: an image")
        if HTML_RE.search(ln):
            problems.append(f"line {n}: raw HTML ({HTML_RE.search(ln).group(0)})")
    title, shift = _title_and_levels(lines)

    order: dict[str, str] = {}
    for ln in lines:
        if not re.match(r"^\[\^[^\]]+\]:", ln):
            for m in FOOTNOTE_RE.finditer(ln):
                order.setdefault(m.group(1), str(len(order) + 1))
    defined = {m.group(1) for ln in lines if (m := re.match(r"^\[\^([^\]]+)\]:", ln))}
    for label in sorted(set(order) - defined):
        problems.append(f"footnote [^{label}] is used but never defined")
    for label in sorted(defined - set(order)):
        problems.append(f"footnote [^{label}] is defined but never used")
    if problems:
        raise ExportRefused("the draft has what the template cannot print:\n  - " + "\n  - ".join(problems))
    if any(k != v for k, v in order.items()):
        notes.append("footnotes renumbered 1 to %d in order of first use" % len(order))

    body, skipped_title = [], False
    for ln in lines:
        m = HEADING_RE.match(ln)
        if m:
            level = len(m.group(1))
            if title is not None and not skipped_title and level == 1:
                skipped_title = True
                continue
            level -= shift
            if level > template.heading_levels:
                raise ExportRefused(f"heading {m.group(2)!r} is level {level}; the template sets "
                                    f"{template.heading_levels} levels")
            body.append("#" * level + " " + m.group(2))
            continue
        ln = FOOTNOTE_RE.sub(lambda f: f"[^{order.get(f.group(1), f.group(1))}]", ln)
        ln = STAR_PAGE_RE.sub(r"\\*", ln)
        body.append(_italicize(ln, italicized))
    out = re.sub(r"[ \t]+$", "", "\n".join(body), flags=re.M)
    out = re.sub(r"\n{3,}", "\n\n", out).strip("\n") + "\n"
    return out, title, italicized, notes


# --------------------------------------------------------------------------
# Front matter and the export
# --------------------------------------------------------------------------
def _yaml(meta, indent: int = 0) -> list[str]:
    """Block YAML; every scalar is a JSON string, which YAML reads as a double-quoted string."""
    pad, out = "  " * indent, []
    for k, v in meta.items():
        if isinstance(v, dict):
            out.append(f"{pad}{k}:")
            out.extend(_yaml(v, indent + 1))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            out.append(f"{pad}{k}:")
            for item in v:
                sub = _yaml(item, indent + 2)
                out.append(f"{pad}  - " + sub[0].lstrip())
                out.extend(sub[1:])
        elif isinstance(v, list):
            out.append(f"{pad}{k}: [" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]")
        else:
            out.append(f"{pad}{k}: {json.dumps(v, ensure_ascii=False)}")
    return out


def export(case_dir: str, draft_path: str, alias: str, doctype: str, caption_path: str,
           mode: str = "brief", use_pdftotext: bool = True, cites=None) -> Export:
    """Run brief check on the draft, refuse it if anything blocks, and return formbook's input file.
    cites is brief check's CiteCheck (None checks nothing on CourtListener, as in the tests)."""
    template = template_for(alias, doctype)
    if not draft_path.lower().endswith((".md", ".txt", ".markdown")):
        raise ExportRefused("the export reads a Markdown draft (.md); formbook's templates take Markdown, "
                            "and a .docx or .pdf would lose its headings and footnotes on the way")
    report = briefcheck.check(case_dir, draft_path, use_pdftotext=use_pdftotext, mode=mode, cites=cites)
    if report.exit_code == 1:
        blocks = [f for f in report.findings if f.severity == "BLOCK"]
        listed = "\n  - ".join(f"line {f.line}: {f.cite}: {f.message}" for f in blocks[:10])
        more = f"\n  ... and {len(blocks) - 10} more" if len(blocks) > 10 else ""
        raise ExportRefused(f"brief check blocks this draft ({report.summary()}), so it is not exported:\n  - "
                            f"{listed}{more}\nFix these, run `matter.py brief check` again, then export.")
    unchecked = sum(1 for f in report.findings if f.severity == "UNCHECKED")
    with open(draft_path, "rb") as f:
        checked = f.read()
    if hashlib.sha256(checked).hexdigest() != report.draft_sha256:
        raise ExportRefused("the draft changed after brief check. Check it again before exporting.")
    try:
        raw = checked.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise ExportRefused("the draft is not valid UTF-8. Save it as UTF-8 and check it again.") from None
    body, title, italicized, notes = convert_body(raw, template)
    meta, cap_notes = check_caption(load_caption(caption_path), template, title)
    notes = cap_notes + notes
    if unchecked:
        notes.insert(0, f"brief check left {unchecked} item(s) for a person to check; read its report before filing")
    if italicized:
        notes.append(f"{len(italicized)} case name(s) put in italics (L.U.Civ.R. 7(b)(5)(C)); short forms, "
                     "signals and \"Id.\" are as you wrote them")
    sha = report.draft_sha256
    head = [
        f"# Exported by Corpus Open for formbook's {template.alias} {template.doctype} template",
        f"# ({template.court}): {template.folder}",
        f"# Draft: {os.path.basename(draft_path)} (sha256 {sha[:16]}). Brief check: {report.summary().splitlines()[0]}",
        f"# {CREDIT}",
        "# Not legal advice. Check every page against the court's current rules before you file.",
    ]
    text = "---\n" + "\n".join(head + _yaml(meta)) + "\n---\n\n" + body
    return Export(text=text, template=template, brief_summary=report.summary(), unchecked=unchecked,
                  italicized=italicized, notes=notes + [template.rule_note])
