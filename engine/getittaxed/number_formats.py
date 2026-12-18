"""Resolve numeric display units, including percentages and calendar serials.

This module reads the captured workbook's styles. It never changes styles or
converts financial values. Unsupported or value-dependent formatting remains
explicit instead of guessing from a heading, model response or numeric magnitude.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
TAG = "{" + NS + "}"
CONDITION = re.compile(r"^(<=|>=|<>|=|<|>)([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?)$")
XSTRING_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def _unescape(value):
    # One pass is intentional: _x005F_x0025_ encodes the literal text _x0025_,
    # whereas _x0025_ encodes a real percent format character.
    return XSTRING_ESCAPE.sub(lambda match: chr(int(match[1], 16)), value)


def _sections(code):
    sections, raw, tokens, condition, printed_percent = [], [], [], None, False
    index, quoted = 0, False
    while index < len(code):
        character = code[index]
        if character == '"':
            raw.append(character); quoted = not quoted; index += 1; continue
        if character in ("\\", "_", "*") and not quoted:
            if index + 1 == len(code):
                raise ValueError("Number format ends in an incomplete escape or spacing instruction.")
            if character in ("\\", "*") and code[index + 1] == "%":
                printed_percent = True
            raw.extend(code[index:index + 2]); index += 2; continue
        if quoted:
            printed_percent |= character == "%"
            raw.append(character); index += 1; continue
        if character == "[":
            end = code.find("]", index + 1)
            if end < 0:
                raise ValueError("Number format has an unclosed bracket instruction.")
            content = code[index + 1:end]
            matched = CONDITION.fullmatch(content)
            if matched:
                if condition is not None:
                    raise ValueError("A number-format section has more than one condition.")
                bound = Decimal(matched[2])
                if not bound.is_finite() or abs(bound.as_tuple().exponent) > 1000:
                    raise ValueError("Number-format condition is outside the supported decimal range.")
                condition = {"operator": matched[1], "value": matched[2]}
            elif content[:1] in ("<", ">", "="):
                raise ValueError("Number-format condition is not a supported exact numeric comparison.")
            elif re.fullmatch(r"hh?|mm?|ss?", content, re.I):
                tokens.append("[" + content + "]")
            elif content.upper() in {"$-F800", "$-F400"}:
                # System long-date and time codes can appear without an
                # explicit pattern. Ordinary locale/currency tags stay inert.
                tokens.append("d" if content.upper() == "$-F800" else "h")
            raw.extend(code[index:end + 1]); index = end + 1; continue
        if character == ";":
            sections.append({"code": "".join(raw), "tokens": "".join(tokens), "condition": condition, "printed_percent": printed_percent})
            raw, tokens, condition, printed_percent = [], [], None, False
        else:
            raw.append(character); tokens.append(character)
        index += 1
    if quoted:
        raise ValueError("Number format has an unclosed quoted literal.")
    sections.append({"code": "".join(raw), "tokens": "".join(tokens), "condition": condition, "printed_percent": printed_percent})
    if len(sections) > 4:
        raise ValueError("Number format has more than four sections.")
    if any(part["condition"] is not None for part in sections[2:]):
        raise ValueError("Conditions outside the first two numeric sections are unsupported.")
    return sections


def _accept(value, condition):
    expected = Decimal(condition["value"])
    return {"<": value < expected, "<=": value <= expected, ">": value > expected,
            ">=": value >= expected, "=": value == expected, "<>": value != expected}[condition["operator"]]


def _temporal_display(tokens):
    """Classify only unquoted, unescaped operators in the selected section."""
    tokens = tokens.lower()
    if "[" in tokens:
        return "elapsed time"
    clock = "h" in tokens or "s" in tokens or "a/p" in tokens or "am/pm" in tokens
    if "d" in tokens or "y" in tokens or ("m" in tokens and not clock):
        return "date and time" if clock else "date"
    return "time" if clock else None


def analyze_number_format(code, value):
    """Return the active numeric section and its actual unescaped percent operator.

    One percent operator and ordinary non-scaling formats are supported. Mixed
    conditional formats are selected using the final raw stored value. Repeated
    percent operators or mixed comma scaling are explicitly unsupported.
    """
    answer = {"status": "unsupported", "number_format": code}
    try:
        if not isinstance(code, str):
            raise ValueError("The workbook number-format code is unavailable.")
        numeric = Decimal(str(value))
        if not numeric.is_finite():
            raise ValueError("The output value is not a finite number.")
        parts = _sections(_unescape(code))
        numeric_parts = parts[:3]
        conditional = any(part["condition"] is not None for part in numeric_parts)
        if conditional:
            if numeric_parts[0]["condition"] is None:
                raise ValueError("A conditional numeric format must start with an explicit condition.")
            if len(numeric_parts) == 3 and numeric_parts[1]["condition"] is None:
                raise ValueError("A three-section conditional format needs two conditions and one fallback.")
            chosen = next((index for index, part in enumerate(numeric_parts)
                           if part["condition"] is None or _accept(numeric, part["condition"])), None)
            if chosen is None:
                raise ValueError("No numeric section accepts the final value; Excel cannot display it using a matching section.")
        else:
            chosen = (0 if len(numeric_parts) == 1 or numeric > 0 else
                      1 if numeric < 0 else 0 if len(numeric_parts) == 2 else 2)
        part = numeric_parts[chosen]
        count = part["tokens"].count("%")
        if count > 1:
            raise ValueError("Repeated percentage scaling in a number-format section is unsupported.")
        scaled_commas = re.search(r"[0#?](,+)[^0#?]*$", part["tokens"])
        if count and scaled_commas:
            raise ValueError("Combined percentage and comma scaling is not a plain percentage display.")
        answer.update(status="resolved", section=chosen, section_code=part["code"], conditional=conditional,
                      printed_percent=part["printed_percent"], percentage_scaling=count == 1, display_multiplier="100" if count else "1",
                      required_unit="fraction" if count else None)
        if display := _temporal_display(part["tokens"]):
            answer["temporal_display"] = display
    except (ValueError, InvalidOperation) as exc:
        answer["reason"] = str(exc)
    return answer


class NumberFormatCatalog:
    def __init__(self, package, links, read_xml):
        part = next((path for kind, path in links.values() if kind == "styles"), None)
        self.part = part
        self.sha256 = hashlib.sha256(package.read(part)).hexdigest() if part else None
        self.styles, self.differential = [], []
        if part is None:
            self.styles = [{"number_format_id": 0, "number_format": "General", "number_format_status": "resolved",
                            "origin": "default"}]
            return
        root = read_xml(package, part)
        custom = {}
        for node in root.findall(f"{TAG}numFmts/{TAG}numFmt"):
            identity = int(node.get("numFmtId", "-1"))
            if identity < 0 or identity in custom or node.get("formatCode") is None:
                raise ValueError("Duplicate or invalid workbook number-format definition.")
            custom[identity] = node.get("formatCode")
        bases = root.findall(f"{TAG}cellStyleXfs/{TAG}xf")
        for xf in root.findall(f"{TAG}cellXfs/{TAG}xf"):
            identity = xf.get("numFmtId")
            base_id = int(xf.get("xfId", "0"))
            unknown = None
            if identity is None:
                parent = bases[base_id] if 0 <= base_id < len(bases) else None
                if parent is not None and parent.get("numFmtId", "0") != "0":
                    unknown = "Cell format omits numFmtId while its named style declares a nondefault number format."
                identity = "0"
            item = self._format(int(identity), custom)
            # Excel's applyNumberFormat controls future named-style updates;
            # it does not erase the stored cellXf numFmtId when false/absent.
            item.update(base_style_id=base_id, apply_number_format=xf.get("applyNumberFormat"))
            if unknown:
                item.update(number_format_status="unresolved", reason=unknown)
            self.styles.append(item)
        if not self.styles:
            self.styles.append(self._format(0, custom))
        for dxf in root.findall(f"{TAG}dxfs/{TAG}dxf"):
            node = dxf.find(TAG + "numFmt")
            if node is None:
                self.differential.append(None)
            else:
                item = self._format(int(node.get("numFmtId", "0")), custom)
                if node.get("formatCode") is not None:
                    item.update(number_format=node.get("formatCode"), number_format_status="resolved", origin="differential")
                self.differential.append(item)

    @staticmethod
    def _format(identity, custom):
        code = custom.get(identity, BUILTIN_FORMATS.get(identity))
        return {"number_format_id": identity, "number_format": code,
                "number_format_status": "resolved" if code is not None else "unresolved",
                "origin": "custom" if identity in custom else "builtin",
                **({"reason": "The builtin or custom number-format code is not available."} if code is None else {})}

    def fields(self, style, source):
        if type(style) is not int or not 0 <= style < len(self.styles):
            return {"number_format": None, "number_format_id": None, "number_format_status": "unresolved",
                    "number_format_source": source, "number_format_style": style,
                    "number_format_reason": "The requested cell format is absent from the workbook style collection."}
        item = self.styles[style]
        return {"number_format": item["number_format"], "number_format_id": item["number_format_id"],
                "number_format_status": item["number_format_status"], "number_format_source": source,
                "number_format_style": style,
                **({"number_format_reason": item["reason"]} if item.get("reason") else {})}

    def snapshot(self):
        return {"styles_part": self.part, "styles_sha256": self.sha256, "cell_formats": self.styles,
                "differential_formats": self.differential}


class WorksheetNumberFormats:
    def __init__(self, tree, catalog):
        self.catalog = catalog
        self.cells = {cell.get("r"): cell for cell in tree.iter(TAG + "c")}
        self.rows = {int(row.get("r")): int(row.get("s", "0")) for row in tree.iter(TAG + "row")
                     if row.get("customFormat", "0") in ("1", "true")}
        self.columns = [{"min": int(node.get("min")), "max": int(node.get("max")), "style": int(node.get("style"))}
                        for node in tree.iter(TAG + "col") if node.get("style") is not None]
        self.overrides = []
        for definition in tree.iter(TAG + "conditionalFormatting"):
            for rule in definition.findall(TAG + "cfRule"):
                identity = rule.get("dxfId")
                if identity is None:
                    continue
                index = int(identity)
                dxf = catalog.differential[index] if 0 <= index < len(catalog.differential) else {"number_format_status": "unresolved"}
                if dxf is not None:
                    self.overrides.append({"ranges": definition.get("sqref", "").split(), "dxf_id": index,
                                           "type": rule.get("type"), "priority": rule.get("priority"),
                                           "number_format": dxf.get("number_format"),
                                           "reason": "A conditional-formatting rule can override this cell's number format; its rule is not evaluated by the percentage publication guard."})

    def fields(self, address):
        node = self.cells.get(address)
        if node is not None and node.get("s") is not None:
            return self.catalog.fields(int(node.get("s")), "cell")
        row, column = coordinate_to_tuple(address)
        if row in self.rows:
            return self.catalog.fields(self.rows[row], "row")
        styles = {item["style"] for item in self.columns if item["min"] <= column <= item["max"]}
        if len(styles) > 1:
            return {"number_format": None, "number_format_id": None, "number_format_status": "unresolved",
                    "number_format_source": "column", "number_format_style": None,
                    "number_format_reason": "Overlapping column definitions declare different default number formats."}
        return self.catalog.fields(next(iter(styles)) if styles else 0, "column" if styles else "default")

    def snapshot(self):
        return {"rows": [{"row": row, "style": style} for row, style in sorted(self.rows.items())],
                "columns": self.columns}


class SnapshotNumberFormats:
    """Use the captured style catalogue without reopening a mutable user file."""

    def __init__(self, sheet, catalogue):
        self.catalog = NumberFormatCatalog.__new__(NumberFormatCatalog)
        self.catalog.styles = catalogue.get("cell_formats", [])
        self.cells = {cell["address"]: cell for cell in sheet.get("cells", [])}
        defaults = sheet.get("number_format_defaults", {})
        self.rows = {item["row"]: item["style"] for item in defaults.get("rows", [])}
        self.columns = defaults.get("columns", [])
        self.overrides = sheet.get("number_format_overrides", [])

    def fields(self, address):
        cell = self.cells.get(address, {})
        if "number_format_status" in cell:
            return {key: value for key, value in cell.items() if key.startswith("number_format")}
        row, column = coordinate_to_tuple(address)
        if row in self.rows:
            return self.catalog.fields(self.rows[row], "row")
        styles = {item["style"] for item in self.columns if item["min"] <= column <= item["max"]}
        if len(styles) > 1:
            return {"number_format": None, "number_format_id": None, "number_format_status": "unresolved",
                    "number_format_source": "column", "number_format_style": None,
                    "number_format_reason": "Overlapping column definitions declare different default number formats."}
        return self.catalog.fields(next(iter(styles)) if styles else 0, "column" if styles else "default")


def covers(area, address):
    column1, row1, column2, row2 = range_boundaries(area.replace("$", ""))
    row, column = coordinate_to_tuple(address)
    return ((column1 is None or column1 <= column) and (column2 is None or column <= column2)
            and (row1 is None or row1 <= row) and (row2 is None or row <= row2))


def check_write_format(write, fields, *, original_formula=None, overrides=()):
    """Return an explicit issue, or a successful display-unit observation."""
    formula = write.get("kind") == "formula"
    value = write.get("cached_value") if formula else write.get("value")
    numeric = write.get("value_type") in ("decimal", "number") or type(value) in (Decimal, int)
    if not numeric or value is None or isinstance(value, bool):
        return None, None
    observed = {"sheet": write["sheet"], "cell": write["cell"], "unit": write.get("unit"), **fields}
    for override in overrides:
        try:
            applies = any(covers(area, write["cell"]) for area in override["ranges"])
        except (ValueError, TypeError):
            applies = True
        if applies:
            return {**observed, "category": "number_format_unsupported", "reason": override["reason"]}, None
    if fields.get("number_format_status") != "resolved":
        return {**observed, "category": "number_format_unsupported", "reason": fields.get("number_format_reason", "The effective destination number format is unresolved.")}, None
    analysis = analyze_number_format(fields.get("number_format"), value)
    if analysis["status"] != "resolved":
        return {**observed, "category": "number_format_unsupported", "reason": analysis["reason"]}, None
    observed["format_analysis"] = analysis
    unit = write.get("unit")
    unchanged_formula = formula and write.get("value") == original_formula and original_formula
    if not analysis["section_code"].strip():
        return {**observed, "category": "number_format_unsupported",
                "reason": "The selected number format section hides the numeric output."}, None
    if display := analysis.get("temporal_display"):
        # A verified calendar function can supply an Excel serial. An
        # arithmetic result, including a difference of two dates, cannot be
        # treated as one just because the template retained a date style.
        from .formula_arrays import outer_function
        name = outer_function(original_formula) if unchanged_formula else None
        number = Decimal(str(value))
        date = (display in {"date", "date and time"} and name in {"DATE", "EDATE", "EOMONTH", "WORKDAY", "WORKDAY.INTL"}
                and number >= 0 and number == number.to_integral_value())
        clock = display in {"time", "elapsed time"} and name == "TIME" and 0 <= number < 1
        if unit is None and not analysis["percentage_scaling"] and (date or clock):
            return None, {**observed, "unit_basis": "preserved_temporal_formula", "function": name}
        return {**observed, "category": "number_format_unsupported",
                "reason": f"The destination format displays a number as {display}. "
                          "This result has no matching verified calendar or time unit. "
                          "Use a numeric format for an amount."}, None
    if is_date_format(analysis["number_format"]):
        # Some readers infer the cell type from the first section regardless
        # of sign, condition or a quoted semicolon. Never certify a number
        # that reopens as a date in the application's own workbook reader.
        return {**observed, "category": "number_format_unsupported",
                "reason": "The workbook reader interprets this numeric format as a date or time."}, None
    if unit is not None and unit not in {"fraction", "percent_points"}:
        return {**observed, "category": "percentage_unit", "reason": "The numeric output declares an unsupported percentage unit."}, None
    if unit == "fraction" and analysis["printed_percent"] and not analysis["percentage_scaling"]:
        return {**observed, "category": "percentage_unit",
                "reason": "A literal percent sign displays the stored fraction without multiplying by 100. "
                          "Use a percentage format or supply verified percentage points."}, None
    if analysis["percentage_scaling"] and unit != "fraction":
        if unit is None and unchanged_formula:
            observed["unit_basis"] = "preserved_user_authored_formula"
        else:
            reason = ("The destination number format multiplies its stored value by 100. Percentage-point output would be scaled twice; publish a verified fraction instead."
                      if unit == "percent_points" else
                      "The destination number format multiplies its stored value by 100, but the numeric output has no verified fraction unit.")
            return {**observed, "category": "percentage_unit", "reason": reason}, None
    return None, observed if unit is not None or analysis["percentage_scaling"] else None
