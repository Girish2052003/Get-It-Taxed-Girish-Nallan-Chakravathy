"""Template-free input contract: named records or tabular dumps with a heading row.

Analytics explicitly treats the first populated row of an ordinary grid as field
names. Other ambiguous structures are refused, not dropped. The audit reader and
its stricter requirement-specific heading decisions remain unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

from . import analytics_accounting, sources
from .analytics_clock import as_clock, as_day, clock_bound, in_bounds, observation
from .numeric_literals import NUMBER


# These are suggested semantic roles, not a required schema. Any named column
# may be selected as a metric, dimension, date or explicit role by the caller.
_ALIASES = {
    "amount": ("amount", "value", "sales", "revenue", "sales amount", "sales value",
               "net amount", "net sales", "sales revenue", "total sales", "turnover", "line amount", "amt"),
    "quantity": ("qty", "quantity", "units", "units sold", "sales qty", "quantity sold"),
    "customer": ("customer", "customer name", "customer id", "customer code", "client", "buyer"),
    "area": ("area", "region", "territory", "district", "zone", "location"),
    "product": ("item", "item name", "item code", "sku", "product", "product name", "product id"),
    "manufacturer": ("manufacturer", "manufacturer id", "manufacturer code"),
    "category": ("category", "category id", "product category"),
    "brand": ("brand", "brand id", "brand code"),
    "product_segment": ("product segment", "item segment"),
    "distributor": ("distributor", "distributor id", "distributor code"),
    "territory_manager": ("territory manager", "territory manager id"),
    "supplier": ("vendor", "vendor id", "supplier", "supplier id", "supplier code"),
    "account": ("account", "account id", "account number", "account code"),
    "seller": ("salesman", "sales man", "sales person", "salesperson", "sales rep", "representative",
               "sales representative", "seller", "agent"),
    "invoice": ("invoice", "invoice id", "invoice number", "invoice no", "bill no", "bill number"),
    "occasion": ("visit id", "purchase occasion", "occasion id", "visit number"),
    "transaction": ("transaction", "transaction id", "transaction no", "line id", "order id"),
    "company": ("company", "company name", "company id", "organization"),
    "branch": ("branch", "branch name", "branch id", "store"),
    "currency": ("currency", "currency code"),
    "unit": ("unit", "unit of measure", "uom"),
    "target": ("sales target", "target", "quota", "target amount", "revenue target"),
    "cost": ("cost", "total cost", "cost of goods sold", "cogs", "line cost"),
    "average_inventory": ("average inventory", "average inventory value", "average stock value"),
    "movement": ("stock movement", "net movement", "inventory movement"),
    "returns": ("returns", "return amount", "return value", "sales returns"),
    "return_qty": ("return quantity", "return qty", "returned units"),
    "return_document": ("return document", "return document id", "return id", "return invoice id",
                        "credit note id", "credit note number"),
    "date": ("date", "sales date", "sale date", "transaction date", "invoice date",
             "posting date", "period", "month", "year", "timestamp", "datetime", "date time", "transaction timestamp"),
}
_MEASURES = {"amount", "quantity", "target", "cost", "returns", "return_qty", "movement"}
COUNT_METRIC = "Count of rows"
_NUMBER = re.compile(NUMBER + r"(?:[eE][+-]?[0-9]+)?")


def missing(value):
    """Treat empty or whitespace-only keys as absent, preserving every other spelling."""
    return value is None or isinstance(value, str) and not value.strip()


def normalize(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("A field name must be nonempty text")
    return " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", name).casefold()).split()) or name


def resolve(columns, name):
    if name in columns:
        return name
    matches = [c for c in columns if normalize(c) == normalize(name)]
    if len(matches) != 1:
        raise ValueError(f"Unknown or ambiguous field {name!r}. Choose one of {', '.join(columns)}.")
    return matches[0]


def roles_for(columns, overrides):
    if not isinstance(overrides, dict) or set(overrides) - _ALIASES.keys():
        raise ValueError("Unknown schema role")
    roles = {}
    for role, labels in _ALIASES.items():
        matches = [c for c in columns if normalize(c) in labels]
        if len(matches) == 1:
            roles[role] = matches[0]
    for role, name in overrides.items():
        if name is None:
            roles.pop(role, None)
        elif name in columns:
            roles[role] = name
    if len(set(roles.values())) != len(roles):
        raise ValueError("A physical field has conflicting schema roles")
    return roles


def decimal_value(raw, separator="."):
    """Never infer decimal commas from ambiguous spellings. No float coercion."""
    if raw is None or isinstance(raw, (bool, float)):
        return None
    token = str(raw).strip().replace("−", "-")
    if len(token) > 160:
        return None
    if token.startswith("(") and token.endswith(")") and token[1:2] not in ("+", "-"):
        token = "-" + token[1:-1]
    if separator == ",":
        token = token.translate(str.maketrans(".,", ",."))
    if not _NUMBER.fullmatch(token):
        return None
    try:
        value = Decimal(token.replace(",", ""))
    except ArithmeticError:
        return None
    if not value.is_finite() or abs(value.as_tuple().exponent) > 300:
        return None
    # Reconstruct the signed integer coefficient and radix independently. In
    # particular never trust binary floating point or a rounded intermediate.
    source = str(raw).strip().replace("−", "-")
    polarity = -1 if source[0] in "(-" else 1
    body = source[1:-1] if source.startswith("(") else source.lstrip("+-")
    coefficient, _, exp = body.casefold().partition("e")
    whole, _, decimals = coefficient.partition(separator)
    digits = whole.replace("," if separator == "." else ".", "") + decimals
    power = int(exp or 0) - len(decimals)
    expected = polarity * int(digits) * Fraction(10) ** power
    if Fraction(value) != expected:
        raise ArithmeticError("Numeric source spelling and parsed decimal disagree")
    return value


def day(raw, pattern=None):
    return as_day(observation(raw, pattern)[0])


@dataclass(slots=True)
class Record:
    ref: str
    fields: dict
    links: list = field(default_factory=list)
    amount: Decimal | None = None
    accounting: dict | None = None
    when: date | None = None
    instant: date | datetime | None = None
    precision: str = ""
    original: str = ""
    midnight: dict = field(default_factory=dict)


@dataclass
class Table:
    columns: list
    records: list
    info: dict
    roles: dict


def _read_table(inventory, table, index, overrides, melt):
    meta = table["metadata"]
    # A validated first-line separator directive may precede the header.
    # Other possible preambles still need an explicit structural decision.
    directive = meta.get("separator_directive")
    prefix = meta.get("preamble", [])
    has_separator = bool(directive and len(prefix) == 1 and prefix[0].get("row") == 1
                         and prefix[0].get("line_end") == 1 and (meta.get("header_candidate") or {}).get("row") == 2)
    if prefix and not has_separator and not melt and meta.get("format") in {"xlsx", "xlsm", "xltx", "xltm"}:
        from .analytics_layout import report_table
        info = {"id": f"S{index}", "path": table["path"], "sheet": table["sheet"],
                "sha256": table["sha256"], "reader": inventory["index_version"], "format": meta["format"],
                "table": table["table_no"], "source_rows": table["row_count"]}
        protected = {phrase for role in ("company", "branch", "currency", "unit", "date") for phrase in _ALIASES[role]}
        protected.add(normalize(COUNT_METRIC))
        columns, records = report_table(inventory, table, info, normalize, Record, decimal_value, protected)
        roles = roles_for(columns, overrides)
        for role, value in info["layout"]["declared_scope"].items():
            matches = {c for c in columns if normalize(c) in _ALIASES[role]}
            if role in roles:
                matches.add(roles[role])
            if any(row.fields[key] != value for row in records for key in matches):
                raise ValueError(f"A {role} banner conflicts with one or more detail records.")
        return Table(columns, records, info, roles)
    if (meta.get("record_type") == "text" or meta.get("unresolved_population_ranges")
            or (prefix and not has_separator)):
        raise ValueError(f"{table['path']}: supply named records or a table beginning with unique headings and no unresolved ranges")
    columns = table["columns"]
    names = {}
    if meta.get("generated_headings"):
        # A caller explicitly supplying every numeric month/category label
        # can resolve an otherwise ambiguous mixed heading without losing data.
        original = (meta.get("header_candidate") or {}).get("values", [])
        headers = [str(x).strip() if x is not None else "" for x in original]
        if (not melt or not isinstance(melt, list) or not set(melt).issubset(headers)
                or len(columns) != len(headers) or not all(headers)):
            raise ValueError(f"{table['path']}: supply unique named headings or identify the wide-format fields")
        names = dict(zip(columns, headers))
        columns = headers
    if not columns or len({normalize(c) for c in columns}) != len(columns):
        raise ValueError(f"{table['path']}: supply unique column names")
    info = {"id": f"S{index}", "path": table["path"], "sheet": table["sheet"],
            "sha256": table["sha256"], "reader": inventory["index_version"], "format": meta.get("format"),
            "table": table["table_no"], "columns": columns, "positions": meta.get("column_positions", {}),
            "header_row": meta.get("header_row"), "source_rows": table["row_count"]}
    if names:
        info["positions"] = {names[k]: v for k, v in info["positions"].items()}
    candidate = meta.get("header_candidate")
    expected = candidate["row"] if candidate else None
    records = []
    skipped = 0
    for row in sources.iter_records(inventory, table["id"]):
        evidence, values = row["evidence"], row["values"]
        if names:
            values = {names[c]: v for c, v in values.items()}
        ref = f"{info['id']}:{row['row']}"
        if evidence.get("unavailable_cells"):
            raise ValueError(f"{ref} has unavailable formulas or errors. Supply independently confirmed values.")
        if has_separator and row["row"] == 1:
            raw = list(values.values())
            if (not raw or str(raw[0]).casefold() != "sep=" or any(v not in ("", None) for v in raw[1:])
                    or evidence.get("line_end") != 1 or evidence.get("row_role") != "ambiguous_section"):
                raise ValueError(f"{ref} does not match the declared separator")
            info["separator_directive"] = directive
            skipped += 1
            continue
        if expected is not None and row["row"] == expected and not records:
            if (evidence.get("row_role") != "ambiguous_header" or skipped != int(has_separator)
                    or any(str(values[c]).strip() != c for c in columns)):
                raise ValueError(f"{ref} is not a unique named heading row")
            info["header_row"] = expected
            skipped += 1
            continue
        if evidence.get("row_role", "detail") != "detail":
            raise ValueError(f"{ref} requires a structural decision ({evidence['row_role']})")
        if any(isinstance(v, (dict, list, float)) for v in values.values()):
            raise ValueError(f"{ref} requires flat text or exact numeric fields")
        records.append(Record(ref, values))
    if len(records) + skipped != table["row_count"] or (candidate and skipped != 1 + int(has_separator)):
        raise ValueError(f"{table['path']}: row inventory does not reconcile")
    if not records:
        raise ValueError(f"{table['path']}: no detail rows")
    info["detail_rows"] = len(records)
    return Table(columns, records, info, roles_for(columns, overrides))


def read_tables(source, overrides, melt=None):
    if not isinstance(source, (str, Path)) or not str(source).strip():
        raise ValueError("Choose a source file or folder")
    root = Path(source).expanduser().absolute()
    if sources._redirected_source(root.stat(follow_symlinks=False)):
        raise ValueError("Choose the source itself, not a link or reparse point")
    with TemporaryDirectory(prefix="git-analytics-") as directory:
        temp = Path(directory)
        if root.is_file():
            # Never enumerate the siblings of a selected document.
            folder = temp / "input"
            folder.mkdir()
            _, captured = sources._snapshot(root, temp)
            captured.rename(folder / root.name)
        elif root.is_dir():
            folder = root
        else:
            raise ValueError("Choose a regular file or folder")
        inventory = sources.index_sources(folder, temp / "snapshot")
        if inventory["errors"]:
            error = inventory["errors"][0]
            raise ValueError(f"{error['path']}: {error['category']} ({error['message']})")
        if not inventory["tables"]:
            raise ValueError("No readable tables in the selected source")
        sources.verify_inventory_integrity(inventory, require_current_reader=True)
        tables = [_read_table(inventory, t, i, overrides, melt) for i, t in enumerate(inventory["tables"], 1)]
        from .analytics_native_clock import restore_midnight
        for table in tables:
            restore_midnight(inventory, table, normalize)
        return tables, inventory["sha256"]


def _mapping(base, other):
    """Match the complete heading set by names or uniquely evidenced roles."""
    first = {normalize(c): c for c in base.columns}
    mapped = {c: first[normalize(c)] for c in other.columns if normalize(c) in first}
    for role, col in other.roles.items():
        if role in base.roles and col not in mapped and role in {"quantity", "seller"}:
            mapped[col] = base.roles[role]
    if len(set(mapped.values())) != len(mapped):
        raise ValueError("Conflicting aliases would collapse physical columns")
    return mapped


def _eligible(table, separator):
    identifiers = {c for role, c in table.roles.items() if role not in _MEASURES}
    return [c for c in table.columns if c not in identifiers and
            not re.search(r"(?:^| )(?:id|identifier|key|ref|reference|no|code|number|sku|year|zip|postal|phone)$", normalize(c))
            and all(decimal_value(r.fields[c], separator) is not None for r in table.records)]


class _TextRadix:
    """Track competing interpretations separately for each physical text export."""

    def __init__(self, candidates):
        self.possible = {t.info["id"] for t in candidates if t.info["format"] in ("csv", "tsv")}
        self.ambiguous = set()

    def observe(self, ref, raw):
        source = ref.partition(":")[0]
        if source not in self.possible or not isinstance(raw, str) or not ("." in raw or "," in raw):
            return
        other = decimal_value(raw, ",")
        if other is None:
            self.possible.remove(source)
        elif other != decimal_value(raw, "."):
            self.ambiguous.add(source)

    def verify(self, metric, check_radix, warnings):
        conflicts = sorted(self.possible & self.ambiguous)
        if conflicts:
            message = (f"Ambiguous decimal or thousands separator in {metric} ({', '.join(conflicts)}). "
                       "Set decimal_separator to '.' or ',' for the selected text exports.")
            if check_radix:
                raise ValueError(message)
            warnings.append(message + " Applied the API default decimal point.")


def combine(tables, params, warnings, *, check_radix=False):
    signed = analytics_accounting.policy(params) != "reject"
    if signed and (params.get("metric") == COUNT_METRIC or params.get("unpivot")):
        raise ValueError("Choose one original monetary field for the accounting_sign convention.")
    if params.get("metric") == COUNT_METRIC:
        if params.get("duplicates", "retain") != "retain" or any(params.get(k) for k in ("unpivot", "currency_to", "exchange_rates")):
            raise ValueError("Physical row counts require duplicate retention, no unpivot and no currency conversion.")
        for table in tables:
            if any(normalize(c) == normalize(COUNT_METRIC) for c in table.columns):
                raise ValueError("A physical column conflicts with the built-in Count of rows metric.")
            table.columns = [*table.columns, COUNT_METRIC]
            for row in table.records:
                row.fields[COUNT_METRIC] = "1"
    for table in tables:
        layout = table.info.get("layout")
        if layout:
            warnings.append("Report detail is limited to the exact full-column SUM ranges. Banners, headings and totals are retained separately. Formula caches are unused.")
            if layout["unbound_columns"]:
                if params.get("duplicates", "retain") != "retain":
                    raise ValueError("Unbound report fields require duplicate retention.")
                warnings.append("Unnamed or ambiguous fields are preserved by coordinate and excluded from calculations.")
    requested = "Value" if params.get("unpivot") else params.get("metric")
    separator = params.get("decimal_separator", ".")
    if separator not in (".", ","):
        raise ValueError("decimal_separator must be '.' or ','")
    if separator == "," and any(t.info["format"] not in ("csv", "tsv") for t in tables):
        raise ValueError("Decimal comma overrides require text dumps. Workbook and JSON numbers use their stored radix.")
    candidates = []
    for t in tables:
        if requested:
            if any(normalize(requested) == normalize(c) for c in t.columns):
                candidates.append(t)
        elif "amount" in t.roles:
            candidates.append(t)
    if signed and not requested and not candidates:
        raise ValueError("Select the exact monetary field to apply accounting_sign.")
    if not requested and not candidates:
        candidates = [t for t in tables if set(_eligible(t, separator)) - {t.roles.get("target")}]
    if not candidates:
        raise ValueError("No matching complete numeric metric. Choose the exact heading of an additive field.")
    base = candidates[0]
    if not requested and "amount" not in base.roles:
        potential = [c for c in base.columns if normalize(c) in _ALIASES["amount"]]
        if len(potential) > 1:
            raise ValueError("Several possible amounts. Choose an exact metric or amount role.")
    base.columns = base.columns.copy()
    base.info.update(kind="facts", mapping={c: c for c in base.columns})
    for other in candidates[1:]:
        mapped = _mapping(base, other)
        if set(mapped.values()) != set(base.columns) or set(mapped) != set(other.columns):
            raise ValueError(f"{other.info['path']}: incompatible fact schemas. Align field names or narrow the source.")
        for r in other.records:
            r.fields = {mapped[c]: v for c, v in r.fields.items()}
        base.records.extend(other.records)
        other.info.update(kind="facts", mapping=mapped)
    # Detect physical duplicate rows before enriching with lookup attributes.
    duplicates, seen, kept = [], {}, []
    policy = params.get("duplicates", "retain")
    if policy not in ("retain", "exact", "reject"):
        raise ValueError("Choose retain, exact or reject as duplicate policy")
    for record in base.records:
        key = tuple(record.fields[c] for c in base.columns)
        if key in seen:
            duplicates.append({"ref": record.ref, "original": seen[key], "policy": policy})
            if policy == "reject":
                raise ValueError(f"Duplicate row {record.ref} and {seen[key]}")
            if policy == "exact":
                continue
        else:
            seen[key] = record.ref
        kept.append(record)
    if duplicates:
        warnings.append(f"{len(duplicates)} exact duplicate rows. Applied policy {policy}. Review for overlapping exports.")
    before_duplicates = base.records
    base.records = kept
    metrics = _eligible(base, separator)
    if requested:
        metric = resolve(base.columns, requested)
        if metric in {base.roles.get("target"), base.roles.get("average_inventory")}:
            raise ValueError("This non-additive field requires its own grain. Choose an additive metric.")
        if metric not in metrics:
            if not signed and not all(decimal_value(r.fields[metric], separator) is not None for r in kept):
                raise ValueError(f"Missing or invalid amount in {metric}. Correct the source or decimal_separator.")
            metrics.append(metric)
    else:
        possible = [c for c in metrics if c != base.roles.get("target")]
        if "amount" not in base.roles and len(possible) > 1:
            raise ValueError("Multiple numeric measures. Choose the exact heading of the additive metric.")
        metric = base.roles.get("amount") or next(iter(possible), None)
        if signed and metric and metric not in metrics:
            metrics.append(metric)
        if metric not in metrics:
            raise ValueError("Incomplete or invalid amount. No blanks are treated as zero.")
        warnings.append(f"Summing {metric} by default. Confirm the measure and that it is additive.")
    radix = _TextRadix(candidates) if metric != COUNT_METRIC and "decimal_separator" not in params else None
    if radix and radix.possible and not signed:
        for record in before_duplicates:
            radix.observe(record.ref, record.fields[metric])
    del before_duplicates
    from .analytics_relationships import enrich
    enrich(base, tables, metric, params.get("roles", {}), warnings)
    for role, field_name in params.get("roles", {}).items():
        if field_name is not None and base.roles.get(role) != field_name:
            raise ValueError(f"Unknown field for role {role}")
    for sensitive in ("company", "currency", "unit", "branch"):
        names = [c for c in base.columns if normalize(c) in _ALIASES[sensitive]]
        if sensitive not in base.roles and len(names) > 1:
            raise ValueError(f"Multiple possible {sensitive} fields. Select its exact role.")
        if names and base.roles.get(sensitive) not in names:
            raise ValueError(f"Cannot disable or replace a recognized {sensitive} scope. "
                             "Select its exact field or disambiguate the source headings.")
    if signed or metric not in (COUNT_METRIC, base.roles.get("quantity"), base.roles.get("return_qty"),
                                base.roles.get("movement")):
        analytics_accounting.bind(base, metric, params, normalize, decimal_value, tables)
    if radix:
        if signed and radix.possible:
            for record in base.records:
                radix.observe(record.ref, analytics_accounting.numeric_spelling(record, metric))
        radix.verify(metric, check_radix, warnings)
    if signed:
        if params.get("weight_column") and resolve(base.columns, params["weight_column"]) == metric:
            raise ValueError("An accounting amount cannot also serve as its own weight.")
        warnings.append("Applied " + params["accounting_sign"] + " to " + metric +
                        " only. Check the original accounting evidence. Margin and target comparisons are withheld.")
    metrics = [c for c in metrics if c != base.roles.get("target")]
    return base, metric, metrics, duplicates


def _event_heading(column):
    # Tokenize Date, ship_dt, orderDate, EventDT and similar spellings.
    # A trailing identity or label is not an event, even if it looks numeric.
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", column)
    parts = normalize(split).split()
    if parts[-1] in {"id", "code", "label", "format", "key", "number", "notes", "name"}:
        return False
    return (bool({"date", "datetime", "day", "timestamp", "dt"}.intersection(parts))
            or normalize(column) in _ALIASES["date"]
            or bool(re.fullmatch(r"[A-Z0-9]+(?:DT|DATE)", column)))


def _possible_event(raw):
    """Evidence of a competing event only. Never return an inferred date value."""
    if missing(raw):
        return False
    try:
        day(raw)
        return True
    except ValueError:
        pass
    # Ambiguous day/month order may require a choice even though neither
    # spelling is accepted by the default parser. Test calendar validity
    # without using either interpretation in a calculation.
    match = re.fullmatch(r"(\d{1,4})([./-])(\d{1,2})\2(\d{1,4})"
                         r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)?", str(raw).strip())
    if not match:
        return False
    if len(match[1]) == 4 and len(match[4]) <= 2:
        orders = [(match[1], match[3], match[4])]
    elif len(match[4]) == 4 and len(match[1]) <= 2:
        orders = [(match[4], match[1], match[3]), (match[4], match[3], match[1])]
    else:
        return False
    for year, month, number in orders:
        try:
            date(int(year), int(month), int(number))
            return True
        except ValueError:
            continue
    return False


def _date_field(base, params):
    selected = params.get("date_column")
    role = params.get("roles", {}).get("date")
    if selected or role:
        field = resolve(base.columns, selected or role)
        if role and field != role:
            raise ValueError("The chosen Date column and explicit date role disagree. Choose the same event.")
        return field

    named = base.roles.get("date")
    possible = [named] if named else []
    # Lookup dates do not date the original transaction. A recognized
    # heading outranks unrelated text, but cannot settle competing events.
    for column in base.info["mapping"].values():
        if column in base.roles.values():
            continue
        event = _event_heading(column)
        if not named:
            try:
                for record in base.records:
                    day(record.fields[column], params.get("date_format"))
            except ValueError:
                pass
            else:
                possible.append(column)
                continue
        if event and any(_possible_event(r.fields[column]) for r in base.records):
            possible.append(column)
    if len(possible) > 1:
        labels = ", ".join(" ".join(c.split())[:80] for c in possible[:6])
        if len(possible) > 6:
            labels += ", …"
        raise ValueError(f"Multiple possible dates. Choose Date column (date_column) from {labels}. "
                         "For regional dates, also choose the matching Date format (date_format).")
    return possible[0] if possible else None


def scope(base, metric, params, warnings):
    filters = params.get("filters", {})
    if not isinstance(filters, dict):
        raise ValueError("filters must map field names to exact values")
    bound = {resolve(base.columns, key): value for key, value in filters.items()}
    if len(bound) != len(filters):
        raise ValueError("Multiple filters resolve to the same field")
    dates = _date_field(base, params)
    start, end = clock_bound(params.get("start")), clock_bound(params.get("end"))
    if isinstance(start, datetime) and isinstance(end, datetime) and start.utcoffset() != end.utcoffset():
        raise ValueError("Timestamp filters require the same UTC offset.")
    reversed_range = start and end and as_clock(start).replace(tzinfo=None) > as_clock(end, True).replace(tzinfo=None)
    if reversed_range or (not dates and any(params.get(k) for k in ("start", "end", "current", "previous"))):
        raise ValueError("The period needs a date column and ordered inclusive bounds")
    chosen, excluded = [], []
    for r in base.records:
        if any(r.fields[c] != v for c, v in bound.items()):
            excluded.append(r.ref)
            continue
        if dates:
            try:
                r.original = str(r.fields[dates])
                r.instant, r.precision = observation(r.original, params.get("date_format"), allow_year=True)
                if params.get("unpivot") and dates == "Period":
                    r.original = r.fields["Category"]
                    r.instant, r.precision = observation(r.original, allow_year=True)
                r.when = as_day(r.instant)
                if normalize(dates) == "month" and r.precision == "day":
                    r.instant = r.when = r.when.replace(day=1)
                    r.precision = "month"
                if normalize(dates) == "year" and r.precision in ("day", "month"):
                    r.instant = r.when = r.when.replace(day=1, month=1)
                    r.precision = "year"
            except ValueError as exc:
                raise ValueError(f"Invalid or ambiguous date at {r.ref}. {exc}") from exc
            if not in_bounds(r, start, end):
                excluded.append(r.ref)
                continue
        if r.accounting is None:
            r.amount = decimal_value(r.fields[metric], params.get("decimal_separator", "."))
        if r.amount is None:
            raise ValueError(f"Missing or invalid {metric} at {r.ref}")
        chosen.append(r)
    if not chosen:
        raise ValueError("The selected scope has no observed rows")
    if not dates:
        warnings.append("No date field. Comparisons, inactivity and time series are unavailable.")
    else:
        base.roles["date"] = dates
    return chosen, excluded


def verify_units(base, chosen, metric, params):
    """A measure without a recognized monetary role cannot bypass unit checks."""
    roles = base.roles
    money = {roles.get(role) for role in ("amount", "cost", "returns")}
    quantities = {roles[role] for role in ("quantity", "movement", "return_qty") if role in roles}
    weight = resolve(base.info["columns"], params["weight_column"]) if params.get("weight_column") else None
    for role in ("currency", "unit"):
        field_name = roles.get(role)
        if not field_name or role == "currency" and params.get("currency_to"):
            continue
        if role == "unit" and (metric == COUNT_METRIC or metric in money) and weight not in quantities:
            continue
        units = {r.fields[field_name] for r in chosen}
        if len(units) != 1 or any(missing(value) for value in units):
            raise ValueError(f"Mixed or missing {role}. Filter for a single verified unit first.")
