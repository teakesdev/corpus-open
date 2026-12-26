"""Refresh the offline citation index. Run from the repository root, outside tests.

Read only the public Corpus browse hierarchy. No matter, draft, credentials or
rule text are needed. Review changes, especially renumbered or abrogated rules,
before replacing matterkit/data/federal_rules.json with the JSON on stdout.
"""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys
from xml.etree import ElementTree
import json
import re
import urllib.request
from uuid import UUID


def fetch(path):
    request = urllib.request.Request("https://corpuslaw.us/api/" + path,
                                     headers={"User-Agent": "Corpus-Open/1.0 (Federal Rules metadata refresh)"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def subdivisions(xml, code, rules):
    """Read just the USLM designations, never statutory text or advisory notes."""
    root = "/us/usc/t28a/courtRules/" + ("Civil" if code == "FRCP" else "Evid") + "/rule"
    found = set()
    # The Supplemental Rules reuse Civil/rule1 ... Civil/rule8 IDs outside the titles.
    group = "title" if code == "FRCP" else "article"
    for row in xml.findall(".//{*}courtRules/{*}" + group + "/{*}courtRule"):
        rid = row.get("identifier", "")
        if not rid.startswith(root) or rid[len(root):] not in rules:
            continue
        num = rid[len(root):]
        if num in found:
            raise ValueError(f"duplicate {rid}")
        found.add(num)
        sections = []
        for part in row.iter():
            key = part.get("identifier", "")
            if not key.startswith(rid + "/"):
                continue
            path = key[len(rid) + 1:].split("/")
            markers = "".join(f"({token})" for token in path)
            if (part.findtext("{*}num") != f"({path[-1]})" or markers in sections
                    or any(not re.fullmatch("[a-zA-Z0-9]+", token) for token in path)):
                raise ValueError(f"ambiguous subdivision {key}")
            sections.append(markers)
        rules[num]["subdivisions"] = sections
    if set(rules) != found:
        raise ValueError(f"rule absent from XML: {set(rules) - found}")


def build(source):
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != "9007d71d0978af96e2503594c1d0f89b8120dcc128ccea9158fc30c25be3d0f7":
        raise ValueError("expected OLRC release 119-142, usc28a.xml. Review changes before updating the pin.")
    xml = ElementTree.fromstring(raw)
    bodies = fetch("code-bodies")["codeBodies"]
    index = {}
    seen = set()
    for code, prefix in (("FRCP", "Fed. R. Civ. P."), ("FRE", "Fed. R. Evid.")):
        body, = [b for b in bodies if b["jurisdictionShortCode"] == "US" and b["abbreviation"] == code]
        base = "browse?codeBodyId=" + str(UUID(body["id"]))
        root, = fetch(base)["items"]
        if root["citation"] != prefix:
            raise ValueError(f"unexpected root for {code}")
        groups = fetch(base + "&parentId=" + str(UUID(root["nodeId"])))["items"]
        # Supplemental sets have their own designations (including repeated numbers).
        chapters = [g for g in groups if g["nodeType"] == ("title" if code == "FRCP" else "article")]
        if len(chapters) != 11:
            raise ValueError(f"check {code} hierarchy before updating")
        rules = {}
        for group in chapters:
            children = fetch(base + "&parentId=" + str(UUID(group["nodeId"])))["items"]
            if not children:
                raise ValueError(f"empty group {group['citation']}")
            for row in children:
                number = row["designation"]
                node = str(UUID(row["nodeId"]))
                if (row["nodeType"] != "section" or row["citation"] != f"{prefix} {number}"
                        or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[A-Z]?", number)
                        or number in rules or node in seen or not row["heading"]):
                    raise ValueError(f"unexpected or duplicate rule {row['citation']}")
                seen.add(node)
                rules[number] = {"id": node, "title": row["heading"]}
        if len(rules) != {"FRCP": 94, "FRE": 69}[code]:
            raise ValueError(f"review missing or added {code} rules before publishing")
        subdivisions(xml, code, rules)
        index[code] = rules
    return {"release": "119-142", "retrieved": datetime.now(timezone.utc).date().isoformat(), "rules": index}


if __name__ == "__main__":
    print(json.dumps(build(sys.argv[1]), indent=2, ensure_ascii=False, sort_keys=True))
