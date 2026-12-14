"""Recognize one source-declared contiguous report body for local analytics.

A footer is structural evidence only. Cached formulas are never amounts. The
audit planner retains its own, stricter requirement/decision contract.
"""
from collections import Counter
import re
import zipfile

from lxml import etree as ET
from openpyxl.utils import get_column_letter

from . import sources, workbooks as wb
from .analytics_accounting import indicator_heading

_SUM = re.compile(r"=SUM\s*\(\s*\$?([A-Z]{1,3})\$?([1-9]\d*)\s*:\s*\$?([A-Z]{1,3})\$?([1-9]\d*)\s*\)", re.I)
_TOTAL = re.compile(r"(?:grand\s+)?totals?\s*[:.]?", re.I)
_BODY_TOTAL = re.compile(r"\b(?:sub[ _-]*totals?|grand[ _-]*totals?)\b|^totals?\b", re.I)
_SCOPE = re.compile(r"(company|organization|organisation|branch|currency|unit)(?:\s+(?:name|code))?\s*[:=]\s*(.*)", re.I | re.S)
_COUNT = re.compile(r"total\s+(?:no\.?\s+of\s+|number\s+of\s+)?(?:items|records|lines|rows)\s*[:=]\s*(\d+)", re.I)
_STAMP = re.compile(r"(?:\w+\s+)?date\s*:\s*[\w./-]+\s+time\s*:\s*\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?", re.I)


def _require(condition, detail):
    if not condition:
        raise ValueError(f"Unresolved workbook structure. {detail}")


def _footer(row, header, positions, evidence, count):
    formulas = row["evidence"].get("unavailable_cells", {})
    captions = [str(v).strip() for v in row["values"].values() if v not in (None, "")]
    _require(formulas and sum(bool(_TOTAL.fullmatch(v)) for v in captions) == 1,
             "A single final total label and full-column SUM formulas are required.")
    for value in captions:
        if _TOTAL.fullmatch(value) or _STAMP.fullmatch(value):
            continue
        counter = _COUNT.fullmatch(value)
        _require(counter and int(counter[1]) == count, "The footer contains conflicting counts or unexplained values.")
    covered = []
    for address, formula in formulas.items():
        match = _SUM.fullmatch(formula)
        number, column = wb.coordinates(address)
        _require(match and number == row["row"] and column in positions.values()
                 and match[1].upper() == match[3].upper() == get_column_letter(column)
                 and int(match[2]) == header + 1 and int(match[4]) == number - 1,
                 "Every footer formula must sum exactly its own uninterrupted body column.")
        covered.append(column)
        evidence("footer", address, formula=formula)
    return covered


def _confirm_source(inventory, table, heading, end, recorded, population, numeric, decimal_value):
    """Check independent worksheet XML before admitting a SUM-based population.

    Excel skips text in a SUM range. A numeric-looking string cannot prove a
    numeric source column. Stored formula results do not authorize any amount.
    """
    snapshot = next(f["snapshot_path"] for f in inventory["files"] if f["path"] == table["path"])
    remaining = dict(recorded)
    seen = Counter()
    with zipfile.ZipFile(snapshot) as package:
        _, _, sheets = wb.package_layout(package)
        parts = [part for name, _, kind, part in sheets if kind == "worksheet" and name == table["sheet"]]
        _require(len(parts) == 1, "The worksheet identity is ambiguous.")
        with package.open(parts[0]) as stream:
            for _, node in ET.iterparse(stream, events=("end",), tag=(wb.tag("row"), wb.tag("mergeCell")),
                                        resolve_entities=False, no_network=True, load_dtd=False):
                if node.tag == wb.tag("mergeCell"):
                    top, _, bottom, _ = wb.bounds(node.get("ref"))
                    _require(top == bottom and bottom < heading, "Merged body or footer cells are ambiguous.")
                else:
                    for cell in node.findall(wb.tag("c")):
                        address = cell.get("r")
                        number, col = wb.coordinates(address)
                        formula = cell.find(wb.tag("f"))
                        if formula is not None:
                            _require(number == end and cell.get("t", "n") == "n"
                                     and formula.get("t", "normal") == "normal"
                                     and remaining.pop(address, None) == "=" + (formula.text or ""),
                                     "Each formula must be one recorded, plain numeric footer SUM.")
                        if heading < number < end and col in numeric:
                            raw = cell.findtext(wb.tag("v"))
                            value = decimal_value(raw)
                            _require(cell.get("t", "n") == "n" and value is not None and
                                     value == decimal_value(population[number-heading-1].fields[numeric[col]]),
                                     "A required SUM column includes a nonnumeric or inconsistent stored value.")
                            seen[col] += 1
                node.clear()
                while node.getprevious() is not None:
                    del node.getparent()[0]
    _require(wb.digest_file(snapshot) == table["sha256"], "The verified source changed during layout checks.")
    _require(not remaining and all(seen[col] == len(population) for col in numeric),
             "The worksheet is missing a formula or a required SUM operand.")


def report_table(inventory, table, info, normalize, record_type, decimal_value, protected):
    """Use only the verified source index. Preserve every non-detail cell and unbound field."""
    meta = table["metadata"]
    _require(meta.get("format") in {"xlsx", "xlsm", "xltx", "xltm"} and not any(meta.get(k) for k in (
        "native_range", "unresolved_population_ranges", "computation_features", "header_paths", "preamble_storage")),
        "Supply a plain worksheet without unresolved computed populations.")
    candidate = meta.get("header_candidate") or {}
    heading = candidate.get("row")
    positions = meta["column_positions"]
    width = len(positions)
    prefix = meta.get("preamble", [])
    _require(len(inventory["tables"]) == 1,
             "Analyze one SUM-bounded report at a time. Combined report scope and currency are not established.")
    _require(prefix and type(heading) is int and width >= 2 and
             sorted(positions.values()) == list(range(1, width + 1)),
             "A single complete header with physical column coordinates is required.")
    expected_roles = {"ambiguous_section": len(prefix), "ambiguous_header": 1, "ambiguous_summary": 1}
    _require(meta.get("structural_counts") == expected_roles,
             "Expected one heading, a contiguous body and one total. Resolve all other structural rows first.")
    columns, bindings, unbound, evidence, body = [], {}, [], [], []
    covered, formulas, scope = [], {}, {}
    end = heading + table["row_count"] - len(prefix) - 1

    def remember(role, cell, value=None, formula=None, merge=None):
        evidence.append({"source": info["id"], "sheet": table["sheet"], "role": role, "cell": cell,
                         "value": value, "formula": formula, "merge": merge})

    def preserve(role, row, fields, merge=None):
        for key in fields:
            value = row["values"][key]
            if value not in (None, "") or role == "heading":
                remember(role, wb.address(row["row"], positions[key]), value=value, merge=merge)

    for i, row in enumerate(sources.iter_records(inventory, table["id"])):
        n, values, fields = row["row"], row["values"], row["evidence"]
        role = fields.get("row_role", "detail")
        merges = fields.get("horizontal_merges", [])
        if i < len(prefix):
            present = [k for k, v in values.items() if v not in (None, "")]
            _require(n == prefix[i]["row"] and n < heading and role == "ambiguous_section"
                     and not fields.get("unavailable_cells") and len(merges) == len(present) == 1
                     and positions[present[0]] == 1 and wb.bounds(merges[0]) == (n, 1, n, width)
                     and isinstance(values[present[0]], str) and any(c.isalpha() for c in values[present[0]]),
                     "Preamble rows must be single text banners spanning the full report width.")
            declaration = _SCOPE.fullmatch(values[present[0]].strip())
            if declaration:
                role, declared = declaration[1].casefold(), declaration[2].strip()
                if role in {"organization", "organisation"}:
                    role = "company"
                _require(declared and scope.get(role, declared) == declared,
                         "A banner has conflicting or incomplete scope declarations.")
                scope[role] = declared
            preserve("preamble", row, positions, merges[0])
            continue
        _require(not merges and n == heading + i - len(prefix),
                 "A gap, merged field or overlapping row interrupts the report body.")
        if n == heading:
            _require(role == "ambiguous_header" and not fields.get("unavailable_cells"),
                     "A complete textual heading row is required.")
            labels = {key: str(v).strip() for key, v in values.items() if v is not None and str(v).strip()}
            counts = Counter(normalize(v) for v in labels.values())
            _require(not any(count > 1 and (key in protected or indicator_heading(key))
                             for key, count in counts.items()),
                     "Binding several possible scope, date, unit or accounting fields would be ambiguous.")
            for key in positions:
                label = labels.get(key)
                if label and counts[normalize(label)] == 1 and any(c.isalpha() for c in label):
                    bindings[key] = label
                    columns.append(label)
                else:
                    unbound.append(key)
            _require(len(columns) >= 2, "Too few unique named columns.")
            preserve("heading", row, positions)
        elif n == end:
            _require(role == "ambiguous_summary" and body, "A final total must follow nonempty detail.")
            covered = _footer(row, heading, positions, remember, len(body))
            formulas = fields["unavailable_cells"]
            preserve("footer", row, positions)
        else:
            _require(n < end and role == "detail" and not fields.get("unavailable_cells")
                     and not fields.get("unavailable_fields"), "Unavailable cells or additional sections in the detail range.")
            _require(not any(isinstance(v, str) and _BODY_TOTAL.search(v.strip()) for v in values.values()),
                     "An additional total label interrupts the detail range.")
            projected = {label:values[key] for key, label in bindings.items()}
            _require(sum(v not in (None, "") for v in projected.values()) >= 2,
                     "A proposed detail row has too few identified fields.")
            preserve("unbound", row, unbound)
            body.append(record_type(f"{info['id']}:{n}", projected))

    _require(len(body) + len(prefix) + 2 == table["row_count"] and body and end == heading + len(body) + 1,
             "Source population differs from the declared range.")
    sum_columns = [label for key, label in bindings.items()
                   if positions[key] in covered and all(decimal_value(r.fields[label]) is not None for r in body)]
    _require(sum_columns, "No uniquely named SUM column contains a complete numeric population.")
    checked_columns = {positions[key]: label for key, label in bindings.items() if label in sum_columns}
    _confirm_source(inventory, table, heading, end, formulas, body, checked_columns, decimal_value)
    info.update(header_row=heading, detail_rows=len(body), columns=columns,
                positions={label: positions[k] for k,label in bindings.items()}, structural_evidence=evidence,
                layout={"kind": "sum_bounded", "declared_scope": scope, "preamble_rows": len(prefix), "header_row": heading,
                        "first_row": heading+1, "last_row": end-1, "footer_row": end,
                        "sum_columns": sum_columns, "unbound_columns": [get_column_letter(positions[k]) for k in unbound]})
    return columns, body
