"""Loss-accountable heading and structural row inference for ordinary source grids."""
from collections import Counter
from decimal import Decimal
from fractions import Fraction
import itertools
import re

from openpyxl.utils.cell import get_column_letter

from . import workbooks as wb

_NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?\Z")
_TOTAL = re.compile(r"(?:grand\s+totals?|sub[ -]?totals?|totals?)\s*[:.]?\Z", re.I)
_TOTAL_WORD = re.compile(r"(?:^|\W)(?:sub[ -]?)?totals?(?=\W|$)", re.I)
_SUM_FORMULA = re.compile(r"=(?:SUM|SUBTOTAL|AGGREGATE)\s*\(", re.I)


def _present(value):
    return value is not None and value != ""


def _label(value):
    return isinstance(value, str) and any(c.isalpha() for c in value) and not _NUM.fullmatch(value)


def _value_cell(value):
    """Recognize a possible data value without assigning it a business meaning."""
    if not _present(value):
        return False
    if not isinstance(value, str):
        return True
    # Includes numeric identifiers, percentages and separated numeric dates.
    # Symbol-only headings such as '%' remain labels; no customer vocabulary
    # or fixed physical source position is used to distinguish them.
    return bool(_NUM.fullmatch(value.strip())) or (any(c.isdigit() for c in value)
                                                 and not any(c.isalpha() for c in value))


def _heading(sample):
    """Keep the earliest plausible header and preserve singleton preamble rows."""
    merged_prefix = True
    for i, (_, vals, extra) in enumerate(sample):
        present = {j+1: v for j,v in enumerate(vals) if _present(v)}
        labels = [v for v in present.values() if _label(v)]
        spans = [wb.bounds(area) for area in extra.get("horizontal_merges", ())]
        covered = {c1 for _, c1, _, _ in spans}
        if len(present) >= 2:
            if present.keys() <= covered and not labels and i+1 < len(sample):
                # Hierarchical numeric headings span subcolumns. The leaf row
                # supplies their names; the original higher labels remain cited.
                continue
            if len(labels) >= 2 and (len(labels) == len(present) or (i and merged_prefix)):
                return i
            return i if merged_prefix else 0
        if not present or not present.keys() <= covered:
            merged_prefix = False
    return 0


def _occupied(values, evidence):
    """Unavailable stored cells still occupy their original physical columns."""
    return {i + 1 for i, value in enumerate(values) if _present(value)} | {
        wb.coordinates(cell)[1] for cell in evidence.get("unavailable_cells", {})}


def _candidate_index(sample, chosen):
    if len(_occupied(sample[chosen][1], sample[chosen][2])) <= 1:
        for later in range(chosen + 1, len(sample)):
            if len(_occupied(sample[later][1], sample[later][2])) >= 2:
                return later
    return chosen


def _unavailable_header_boundary(sample, index):
    """Require positive layout or immediate body evidence for unknown captions."""
    for _, values, evidence in sample[:index]:
        present = {i + 1: value for i, value in enumerate(values) if _present(value)}
        anchors = {left for _, left, _, right in map(wb.bounds, evidence.get("horizontal_merges", ()))
                   if left < right}
        if (len(present) >= 2 and present.keys() <= anchors
                and all(_value_cell(value) for value in present.values())):
            return True  # Explicit numeric groups with subordinate text labels.
    if index + 1 >= len(sample):
        return False
    _, following, evidence = sample[index + 1]
    unavailable = {wb.coordinates(cell)[1] - 1 for cell in evidence.get("unavailable_cells", {})}
    # A later transition must not erase an earlier same-shaped possible record.
    # Only the first following substantive row can supply this boundary evidence.
    return any(i < len(following) and i not in unavailable and _value_cell(following[i])
               for i, value in enumerate(sample[index][1]) if _label(value))


def _uncertain_heading(sample, chosen):
    """Retain possible data even when a title or a later header was selected."""
    for row, values, evidence in sample[:chosen]:
        if evidence.get("unavailable_cells"):
            # A later textual heading does not explain an earlier formula or
            # error. Its original row cannot silently disappear into preamble.
            return {"row": row, "values": values, **evidence}
    index = _candidate_index(sample, chosen)
    row, values, evidence = sample[index]
    labels = sum(_label(value) for value in values)
    if ((labels and any(_value_cell(value) for value in values))
            or (evidence.get("unavailable_cells") and any(_label(value) for value in sample[chosen][1])
                and (labels < 2 or not _unavailable_header_boundary(sample, index)))):
        return {"row": row, "values": values, **evidence}
    return None


def retained_header_candidate(metadata, following_rows):
    """Check the captured header boundary with bounded, read-only lookahead.

    Explicit native headers and already-retained uncertain rows keep their own
    contracts. Older ordinary-grid descriptors preserve the exact header and
    preamble; singleton or unavailable-caption candidates need bounded indexed
    body lookahead, shared with the current reader's exact boundary assessment.
    """
    if (metadata.get("native_range") or metadata.get("header_row") is None
            or not isinstance(metadata.get("header_values"), list)):
        return None
    sample = [(item["row"], item["values"], {k: v for k, v in item.items() if k not in {"row", "values"}})
              for item in metadata.get("preamble", ())]
    chosen = len(sample)
    sample.append((metadata["header_row"], metadata["header_values"], metadata.get("header_evidence", {})))
    following = iter(itertools.islice(following_rows, max(0, 64 - len(sample))))
    if len(_occupied(sample[chosen][1], sample[chosen][2])) <= 1:
        for item in following:
            sample.append(item)
            if len(_occupied(item[1], item[2])) >= 2:
                break
    index = _candidate_index(sample, chosen)
    if (sample[index][2].get("unavailable_cells") and sum(_label(value) for value in sample[index][1]) >= 2
            and index + 1 == len(sample)):
        item = next(following, None)
        if item is not None:
            sample.append(item)
    return _uncertain_heading(sample, chosen)


def _numeric(value):
    if not isinstance(value, str) or not value or value[0] not in "+-.0123456789" or len(value) > 160:
        return None
    if not _NUM.fullmatch(value):
        return None
    dec = Decimal(value)
    if abs(dec.as_tuple().exponent) > 300:
        return None
    return Fraction(dec)


def _numeric_fields(values):
    return {i: n for i, v in enumerate(values) if (n := _numeric(v)) is not None}


def _preceding_sum(cell, formula, header_row):
    match = re.fullmatch(r"=(SUM|SUBTOTAL|AGGREGATE)\(([^()]+)\)", formula, re.I)
    if not match:
        return False
    fn, operands = match.groups()
    args = [v.strip().replace("$", "").upper() for v in operands.split(",")]
    if fn.upper() in {"SUBTOTAL", "AGGREGATE"} and args.pop(0) not in {"9", "109"}:
        return False
    if fn.upper() == "AGGREGATE" and (not args or args.pop(0) not in set("01234567")):
        return False
    row, col = wb.coordinates(cell)
    try:
        ranges = [wb.bounds(arg) for arg in args]
    except ValueError:
        return False
    return bool(ranges) and all(c1 == c2 == col and header_row < r1 <= r2 < row
                                for r1, c1, r2, c2 in ranges)


def _full_preceding_sum(cell, formula, header_row):
    """Prove a plain SUM covers the entire preceding body column once.

    This identifies a structural candidate, not an authorized exclusion. A
    partial range or a literal expression can be a legitimate detail value.
    """
    match = re.fullmatch(r"=SUM\s*\(([^()]+)\)", formula, re.I)
    if not match:
        return False
    row, col = wb.coordinates(cell)
    try:
        ranges = sorted(wb.bounds(arg.strip().replace("$", "").upper())
                        for arg in match.group(1).split(","))
    except ValueError:
        return False
    expected = header_row + 1
    for r1, c1, r2, c2 in ranges:
        if c1 != col or c2 != col or r1 != expected or r2 >= row:
            return False
        expected = r2 + 1
    return bool(ranges) and expected == row


def _row_role(values, extra, header, header_row, preamble, numeric, sums, group, last_summary, report_layout):
    present = {i: v for i, v in enumerate(values) if _present(v)}
    if len(present) >= 2 and values == header:
        return "ambiguous_header", "A body row repeats all heading cells; identical values can also be a legitimate record"
    unavailable = extra.get("unavailable_cells", {})
    if not unavailable and tuple(values) in preamble:
        return "ambiguous_section", "A body row repeats source preamble text; repetition alone does not establish a structural role"
    markers = {i for i,v in present.items() if isinstance(v, str) and _TOTAL.fullmatch(v.strip())}
    other_text = set(present) - markers - numeric.keys()
    formulas = [f for f in unavailable.values() if _SUM_FORMULA.match(f)]
    merged = extra.get("horizontal_merges", [])
    checked_formulas = bool(formulas) and all(_preceding_sum(cell, formula, header_row)
                                               for cell, formula in unavailable.items())
    if len(markers) == 1 and not other_text:
        reconciled = bool(numeric) and any(all(i in total and v == total[i] for i,v in numeric.items())
                                           for total in (sums, group))
        if checked_formulas or (not unavailable and reconciled and (report_layout or merged)):
            reason = "Aggregate formula references earlier source amount rows" if checked_formulas else "Report amounts agree exactly with preceding detail sums"
            # A business identifier can itself be "Total", and a calculated
            # detail may sum earlier rows. Neither arithmetic coincidence nor
            # a report title establishes the row's business role. Keep it in
            # the candidate body until a cited task resolves that ambiguity.
            return "ambiguous_summary", reason + "; total wording still requires an explicit detail/summary decision"
        if merged and not unavailable and not numeric:
            extra["section_candidate"] = True
            return "ambiguous_section", "Merged total wording with no amount requires an explicit section/detail decision"
        return "ambiguous_summary", "Total label lacks an independently supported summary shape or matching detail sums"
    if (checked_formulas
            and any(isinstance(v, str) and _TOTAL_WORD.search(v) for v in present.values())
            and all(_full_preceding_sum(cell, formula, header_row)
                    for cell, formula in unavailable.items())):
        # A report footer may combine total captions, dates, counts and amounts
        # with different units from the body. Preserve every value and require
        # a grounded structural decision rather than silently counting it as a
        # transaction or assuming that every total-labelled row can be removed.
        return "ambiguous_summary", "Total wording and SUM formulas cover the preceding body; additional labels or values require explicit structural classification"
    if not present and formulas and len(formulas) == len(unavailable):
        return "ambiguous_summary", "Unlabelled formula-only row may be an individual calculated detail or a summary"
    if len(present) == 1 and not unavailable and len(header) > 1:
        col, value = next(iter(present.items()))
        if _label(value) and any(wb.bounds(area)[1] == col + 1 for area in merged):
            extra["section_candidate"] = True
            return "ambiguous_section", "Single text spans multiple source columns; merging alone does not establish a section"
        if report_layout and _label(value):
            return "ambiguous_section", "Isolated text in a multi-column report may be a section or incomplete detail"
    if last_summary and numeric and set(numeric) == set(present) and set(numeric) <= last_summary and not unavailable:
        return "ambiguous_summary", "Unlabelled numeric row follows a summary in the same amount columns"
    return "detail", ""


def grid_tables(rows, sheet, fmt):
    rows = (r for r in rows if any(_present(v) for v in r[1]) or r[2].get("unavailable_cells"))
    sample = list(itertools.islice(rows, 64))
    if not sample:
        return
    i = _heading(sample)
    rn, values, header_info = sample[i]
    first_width = len(values)
    has_heading = any(_label(value) for value in values)
    uncertain_header = _uncertain_heading(sample, i)
    if uncertain_header:
        # Retain the candidate and any preceding uncertain sections instead
        # of treating a title as a confirmed heading or a detail record.
        has_heading = False
    if not has_heading:
        # Numeric-only, formula-only and uncertain mixed-value cells remain
        # evidence under physical generated headings, including the first row.
        i, rn, values, header_info = -1, None, [], {}
    columns, synthetic, seen = [], [], set()
    meta = {"format": fmt, "record_type": "table", "header_row": rn, "column_positions": {},
            "header_values": values, "generated_headings": synthetic, "preamble": [
                {"row": n, "values": v, **extra} for n, v, extra in (sample[:i] if has_heading else ())],
            "header_inference": ("Mixed or unavailable values have no confirmed header boundary; all rows retained and candidate role unresolved"
                                 if uncertain_header else "Earliest plausible multi-column header in first 64 nonempty rows, with physical merged preamble and positional columns retained"
                                 if has_heading else "No textual heading found; generated physical column names retain every numeric or formula source row"),
            "header_evidence": header_info,
            "structural_counts": {}, "ambiguous_structure_count": 0}
    if uncertain_header:
        meta["header_candidate"] = uncertain_header
    original_names = {str(v).strip() for v in values if _present(v)}

    def extend(width):
        if width > 16384:
            raise ValueError("Source grid exceeds supported spreadsheet width")
        for pos in range(len(columns) + 1, width + 1):
            val = values[pos-1] if pos <= len(values) else None
            name = str(val).strip() if _present(val) else ""
            if not name or name in seen:
                name = f"Column {get_column_letter(pos)}"
                while name in seen or name in original_names:
                    name += "_"
                synthetic.append(name)
            seen.add(name)
            columns.append(name)
            meta["column_positions"][name] = pos

    extend(len(values) if has_heading else first_width)

    def records():
        sums, group, counts = {}, {}, Counter()
        last_summary = set()
        section = None
        preamble = {tuple(p[1]) for p in sample[:i]} if has_heading else set()
        for n, vals, extra in itertools.chain(sample[i+1:], rows):
            extend(len(vals))
            unavailable = extra.get("unavailable_cells", {})
            if unavailable:
                extra["unavailable_fields"] = {
                    columns[wb.coordinates(loc)[1]-1]: {"cell": loc,
                        "category": "unsupported" if value.startswith("=") else "processing_failure", "detail": value}
                    for loc, value in unavailable.items()}
            numeric = _numeric_fields(vals)
            role, reason = _row_role(vals, extra, values, rn or 0, preamble, numeric, sums, group, last_summary,
                                     sheet is not None and bool(preamble))
            if uncertain_header and n == uncertain_header["row"]:
                role, reason = "ambiguous_header", "Mixed or unavailable values may belong to a detail record or an undeclared header"
            elif uncertain_header and n < uncertain_header["row"]:
                role, reason = "ambiguous_section", "Possible preamble before an uncertain heading; original row retained"
            elif (role == "detail" and len(vals) > len(values)
                    and sum(_label(v) for v in vals) >= 2 and all(_label(v) for v in vals if _present(v))):
                role, reason = "ambiguous_header", "A later wider text row could define a distinct source schema"
            last_summary = (set(numeric) | {wb.coordinates(k)[1]-1 for k in unavailable}) if role in {"summary", "ambiguous_summary"} else set()
            if role in {"summary", "section"}:
                group.clear()
            if role == "section":
                section = n
            if role != "detail":
                extra.update(row_role=role, role_reason=reason)
                counts[role] += 1
                if role.startswith("ambiguous_"):
                    meta["ambiguous_structure_count"] += 1
            if role == "detail":
                for j, value in numeric.items():
                    sums[j] = sums.get(j, 0) + value
                    group[j] = group.get(j, 0) + value
            if section is not None and role != "section":
                extra["section_row"] = section
            record = {key: (vals[j] if j < len(vals) else None) for j, key in enumerate(columns)}
            yield n, record, extra
        meta["structural_counts"] = dict(counts)

    yield sheet, columns, meta, records()
