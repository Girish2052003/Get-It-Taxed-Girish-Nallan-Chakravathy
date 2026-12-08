"""Compare a declared grouped source query to original XLSX worksheet XML.

Run from the repository with PYTHONPATH=engine. The manifest, inventory, sources,
template and output may all contain confidential data and belong outside the checkout.
"""

import argparse
import hashlib
import json
import posixpath
import re
import sys
import zipfile
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

from getittaxed import execution, relations

SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_sheet(archive, sheet_name):
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    members = [s for s in workbook.iter(SHEET + "sheet") if s.attrib["name"] == sheet_name]
    if len(members) != 1:
        raise ValueError("Oracle worksheet name does not identify one physical sheet")
    ident = members[0].attrib[LINK]
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    rel = next(r for r in rels if r.attrib["Id"] == ident)
    if rel.get("TargetMode") == "External":
        raise ValueError("Oracle source requires a local worksheet")
    target = rel.attrib["Target"]
    return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))


def raw_values(archive, part):
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        with archive.open("xl/sharedStrings.xml") as source:
            for _, item in ET.iterparse(source):
                if item.tag == SHEET + "si":
                    shared.append("".join(t.text or "" for t in item.iter(SHEET + "t")))
                    item.clear()
    rows, merges = [], set()
    with archive.open(part) as source:
        for _, item in ET.iterparse(source):
            if item.tag == SHEET + "mergeCell":
                start, end = item.attrib["ref"].split(":")
                a = re.fullmatch(r"([A-Z]+)([0-9]+)", start)
                b = re.fullmatch(r"([A-Z]+)([0-9]+)", end)
                if a and b and a[1] != b[1] and a[2] == b[2]:
                    merges.add(start)
            elif item.tag == SHEET + "row":
                rn = int(item.attrib["r"])
                values, formulas = {}, set()
                for cell in item.findall(SHEET + "c"):
                    addr = cell.attrib["r"]
                    col = re.match("[A-Z]+", addr)[0]
                    if cell.find(SHEET + "f") is not None or cell.get("t") == "e":
                        formulas.add(col)
                    raw = cell.findtext(SHEET + "v")
                    if cell.get("t") == "s" and raw is not None:
                        raw = shared[int(raw)]
                    elif cell.get("t") == "inlineStr":
                        raw = "".join(t.text or "" for t in cell.iter(SHEET + "t"))
                    if raw not in (None, ""):
                        values[col] = raw
                rows.append((rn, values, formulas))
                item.clear()
    return rows, merges


def check_declared_source(file, source, spec):
    with zipfile.ZipFile(file) as package:
        rows, merged = raw_values(package, source_sheet(package, source["sheet"]))
    by_row = {n: values for n, values, _ in rows}
    for citation in source.get("cells", []):
        col, row = re.fullmatch(r"([A-Z]+)([0-9]+)", citation["cell"]).groups()
        if by_row[int(row)].get(col) != citation["text"]:
            raise ValueError("Oracle source citation differs from original workbook XML")
    header = by_row[source["header_row"]]
    fields = set(spec["group_by"]) | {m["field"] for m in spec["measures"] if "field" in m}
    fields.update(spec["required_fields"])
    totals = spec.get("skip_labeled_totals")
    if totals:
        fields.add(totals["label_field"])
        fields.update(totals["blank_fields"])
    columns = {}
    for field in fields:
        heading = source.get("fields", {}).get(field, field)
        cells = [c for c, name in header.items() if name == heading]
        if len(cells) != 1:
            raise ValueError("Oracle requires one physical heading cell per declared field")
        columns[field] = cells[0]
    detail, excluded = [], Counter()
    for rn, values, formulas in rows:
        if rn <= source["header_row"] or (source.get("last_row") is not None and rn > source["last_row"]):
            continue
        if not values and not formulas:
            excluded["empty"] += 1
            continue
        if spec.get("skip_merged_sections", False) and len(values) == 1 and not formulas:
            address = next(iter(values)) + str(rn)
            if address in merged:
                excluded["merged_section"] += 1
                continue
        if totals:
            marker = columns[totals["label_field"]]
            blank = [columns[f] for f in totals["blank_fields"]]
            if (
                marker not in formulas
                and values.get(marker) in totals["labels"]
                and all(c not in formulas and values.get(c) in (None, "") for c in blank)
            ):
                excluded["declared_labeled_summary"] += 1
                continue
        required = (
            set(spec["required_fields"])
            | set(spec["group_by"])
            | {m["field"] for m in spec["measures"] if "field" in m}
        )
        if set(columns.values()) & formulas or any(columns[f] not in values for f in required):
            raise ValueError(f"Unclassified or unreadable oracle source row {rn}")
        detail.append((rn, {field: values.get(col) for field, col in columns.items()}))
    return detail, excluded


def oracle(source_root, spec):
    groups, locations, excluded = {}, [], Counter()
    for source in spec["sources"]:
        file = (source_root / source["path"]).resolve()
        file.relative_to(source_root)
        details, structural = check_declared_source(file, source, spec)
        excluded.update(structural)
        with file.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        for row, fields in details:
            key = tuple(fields[name] for name in spec["group_by"])
            values = groups.setdefault(key, [Fraction(0) for _ in spec["measures"]])
            for i, measure in enumerate(spec["measures"]):
                if measure["aggregate"] == "count":
                    values[i] += 1
                elif measure["aggregate"] == "sum":
                    values[i] += Fraction(Decimal(fields[measure["field"]]))
                else:
                    raise ValueError("XML oracle supports grouped counts and exact decimal sums")
            locations.append((source["path"], source["sheet"], sha, row))
    return groups, locations, dict(excluded)


def compare(case, context):
    spec = case["oracle"]
    expected, locations, excluded = oracle(Path(context["inventory"]["root"]).resolve(), spec)
    task = case["task"]
    result = execution.execute_task(task, context)
    proof = execution.verify_task(task, result, context)
    report = {
        "case": case["id"],
        "source_files": len(spec["sources"]),
        "oracle_records": len(locations),
        "oracle_groups": len(expected),
        "oracle_structural_rows": excluded,
        "execution": result.get("status"),
        "category": result.get("category"),
        "verified": proof["passed"],
        "passed": False,
    }
    if not proof["passed"]:
        return {**report, "reason": result.get("reason", proof["reason"])}
    evidence = result["evidence"]
    inputs = {i["id"]: i for i in evidence["inputs"]}
    actual_locations = []
    for refs in evidence["selected_rows"]:
        if len(refs) != 1:
            raise ValueError("XML probe requires a single source row per selected record")
        ((ident, row),) = refs
        item = inputs[ident]
        actual_locations.append((item["path"], item["sheet"], item["sha256"], row))
    width = len(spec["group_by"])
    headings = [*spec["group_by"], *(m["heading"] for m in spec["measures"])]
    body = result["value"]
    header_match = True
    if task["operation"].get("include_headers", True):
        header_match = body[:1] == [headings]
        body = body[1:]
    actual = {tuple(r[:width]): [Fraction(Decimal(x)) for x in r[width:]] for r in body}
    values_match = len(actual) == len(body) and actual == expected
    lineage_match = Counter(actual_locations) == Counter(locations)
    return {
        **report,
        "values_match": values_match,
        "physical_row_hash_membership_match": lineage_match,
        "headings_match": header_match,
        "result_sha256": digest(result["value"]),
        "passed": values_match and lineage_match and header_match,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    commitment = relations.verify_catalog(inventory)
    if not manifest.get("cases"):
        parser.error("Provide at least one declared case")
    results = []
    for case in manifest["cases"]:
        context = {
            "inventory": inventory,
            "verified_catalog_sha256": commitment,
            "template_path": manifest["template_path"],
            "scope": case["scope"],
        }
        try:
            results.append(compare(case, context))
        except (ValueError, KeyError, OSError, ArithmeticError, zipfile.BadZipFile) as exc:
            results.append({"case": case["id"], "passed": False, "reason": str(exc)})
    passed = sum(r["passed"] for r in results)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(
        json.dumps(
            {"catalog_commitment": commitment, "cases": results, "passed": passed, "total": len(results)},
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Matched {passed} of {len(results)} independent worksheet XML cases.")
    return int(passed != len(results))


if __name__ == "__main__":
    sys.exit(main())
