"""Checked dynamic arrays. A shape is derived from operands, never from a cached extent."""
from __future__ import annotations

from collections import Counter
from functools import cmp_to_key
import re

from . import formula_functions as fx

FUNCTIONS = {"SEQUENCE", "SORT", "UNIQUE", "FILTER", "TRANSPOSE", "HSTACK", "VSTACK", "TAKE", "DROP", "ANCHORARRAY",
             "SORTBY", "CHOOSEROWS", "CHOOSECOLS", "TOCOL", "TOROW"}
LIMIT = 100000
OPTION_DEFAULTS = {
    "SEQUENCE": (1, 1, 1, 1), "UNIQUE": (None, False, False), "SORT": (None, 1, 1, False),
    "TOCOL": (None, 0, False), "TOROW": (None, 0, False),
}


def default_operand(name, index):
    from .expressions import ExpressionError
    defaults = OPTION_DEFAULTS[name]
    if index >= len(defaults) or defaults[index] is None:
        raise ExpressionError("Missing required array argument.")
    default = defaults[index]
    return ("bool", default) if type(default) is bool else ("number", str(default))

# Preserve Excel strings while translating the user-facing spill postfix into
# the stored OOXML representation understood by the ordinary tokenizer.
_SPILL = re.compile(r'''"(?:""|[^"])*"|(?<![\w.$])((?:(?:'(?:[^']|'')+'|[\w.]+)!)?\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)#''')


def normalize(formula):
    if "#" not in formula:
        return formula
    return _SPILL.sub(lambda m: "_xlfn.ANCHORARRAY(" + m[1] + ")" if m[1] else m[0], formula)


def function_name(token):
    return token.upper().removeprefix("_XLFN.").removeprefix("_XLWS.")


def _size(rows, columns):
    if min(rows, columns) < 1:
        raise fx.FormulaError("#CALC!", "An empty array cannot spill.")
    if rows > 1048576 or columns > 16384 or rows * columns > LIMIT:
        raise ValueError("Dynamic formula result exceeds the worksheet or calculation budget.")


def _area(rows):
    data = tuple(tuple(row) for row in rows)
    _size(len(data), len(data[0]) if data else 0)
    if any(len(row) != len(data[0]) for row in data):
        raise ValueError("Dynamic output must have one rectangular shape.")
    return fx.Area(data)


def _flag(value):
    if type(value) is bool:
        return value
    if fx._integer(value) in (0, 1):
        return bool(value.numerator)
    raise ValueError("Expected TRUE or FALSE for the array option.")


def _slice(value, drop):
    count = fx._integer(value)
    if drop:
        return slice(count, None) if count >= 0 else slice(None, count)
    return slice(0, count) if count >= 0 else slice(count, None)


def _sequence(ev, args):
    fx._arity("SEQUENCE", args, 1, 4)
    nr = fx._integer(args[0])
    nc = fx._integer(args[1]) if len(args) > 1 else 1
    _size(nr, nc)
    first, step = [args[i] if len(args) > i else ev.number(1) for i in (2, 3)]
    ev.numbers([first, step])
    if ev.independent:
        # The second path advances one term at a time instead of using indexes.
        terms = [first]
        for _ in range(1, nr * nc):
            terms.append(ev.arithmetic("+", terms[-1], step))
        return _area(terms[i:i+nc] for i in range(0, len(terms), nc))
    return _area([ev.arithmetic("+", first, ev.arithmetic("*", step, ev.number(i * nc + j)))
                  for j in range(nc)] for i in range(nr))


def _filter(args):
    fx._arity("FILTER", args, 2, 3)
    matrix, mask = map(fx._matrix, args[:2])
    if len(mask[0]) == 1 and len(mask) == len(matrix):
        flags = [row[0] for row in mask]
        by_column = False
    elif len(mask) == 1 and len(mask[0]) == len(matrix[0]):
        flags = mask[0]
        by_column = True
    else:
        raise fx.FormulaError("#VALUE!", "FILTER mask shape disagrees with the given area.")
    selected = [i for i, flag in enumerate(flags) if (
        flag if isinstance(flag, bool) else False if isinstance(flag, fx.Blank) else _nonzero(flag))]
    if not selected and len(args) == 3:
        if not isinstance(args[2], fx.Area):
            return fx.ScalarFilterFallback(((args[2],),))
        return _area(fx._matrix(args[2]))
    if by_column:
        return _area(tuple(row[i] for i in selected) for row in matrix)
    return _area(matrix[i] for i in selected)


def _nonzero(value):
    if not hasattr(value, "numerator"):
        raise ValueError("FILTER masks require numerical or logical values.")
    return value.numerator != 0


def _compare(ev, x, y, direction):
    if isinstance(x, fx.Blank) or isinstance(y, fx.Blank):
        return int(isinstance(x, fx.Blank)) - int(isinstance(y, fx.Blank))
    return direction * ev.compare(x, y)


def _sort_by(ev, args):
    if len(args) < 2:
        raise ValueError("SORTBY needs a sort key.")
    source = fx._matrix(args[0])
    keys = []
    by_column = None
    for i in range(1, len(args), 2):
        key = fx._matrix(args[i])
        if len(key[0]) == 1 and len(key) == len(source):
            columns = False
        elif len(key) == 1 and len(key[0]) == len(source[0]):
            columns = True
        else:
            raise fx.FormulaError("#VALUE!", "SORTBY key dimensions disagree with source.")
        order = fx._integer(args[i+1]) if i+1 < len(args) else 1
        if order not in (1, -1) or by_column not in (None, columns):
            raise fx.FormulaError("#VALUE!", "Invalid or inconsistent SORTBY order.")
        by_column = columns
        keys.append((fx._flat(args[i]), order))
    def compare(i, j):
        for key, direction in keys:
            delta = _compare(ev, key[i], key[j], direction)
            if delta:
                return delta
        return 0
    rows = list(zip(*source)) if by_column else source
    result = [rows[i] for i in sorted(range(len(rows)), key=cmp_to_key(compare))]
    return _area(zip(*result) if by_column else result)


def apply(ev, name, args):
    if not ev.excel:
        raise ValueError("Array functions require a workbook formula.")
    if name in {"TOCOL", "TOROW"}:
        fx._arity(name, args, 1, 3)
        matrix = fx._matrix(args[0])
        if len(args) > 2 and _flag(args[2]):
            matrix = zip(*matrix)
        ignore = fx._integer(args[1]) if len(args) > 1 else 0
        if ignore not in (0, 1):
            raise ValueError(f"{name} cannot suppress errors in verified operands.")
        items = [item for row in matrix for item in row if not ignore or not isinstance(item, fx.Blank)]
        return _area((value,) for value in items) if name == "TOCOL" else _area([items])
    if name in {"CHOOSEROWS", "CHOOSECOLS"}:
        if len(args) < 2:
            raise ValueError(f"{name} requires one or more positions.")
        matrix = fx._matrix(args[0])
        columns = name == "CHOOSECOLS"
        rows = list(zip(*matrix)) if columns else matrix
        indexes = [fx._integer(item) for arg in args[1:] for item in fx._flat(arg)]
        if any(index == 0 or abs(index) > len(rows) for index in indexes):
            raise fx.FormulaError("#VALUE!", "Chosen position outside array.")
        if columns:
            _size(len(rows[0]), len(indexes))
        else:
            _size(len(indexes), len(rows[0]))
        selected = [rows[i-1 if i > 0 else i] for i in indexes]
        return _area(zip(*selected) if columns else selected)
    if name == "SORTBY":
        return _sort_by(ev, args)
    if name == "SEQUENCE":
        return _sequence(ev, args)
    if name == "FILTER":
        return _filter(args)
    if name in {"HSTACK", "VSTACK"}:
        if not args:
            raise ValueError("Stacking needs at least one array.")
        matrices = [fx._matrix(value) for value in args]
        heights, widths = [len(m) for m in matrices], [len(m[0]) for m in matrices]
        if name == "HSTACK" and len(set(heights)) == 1:
            _size(heights[0], sum(widths))
            return _area(tuple(x for m in matrices for x in m[i]) for i in range(heights[0]))
        if name == "VSTACK" and len(set(widths)) == 1:
            _size(sum(heights), widths[0])
            return _area(row for m in matrices for row in m)
        raise fx.FormulaError("#N/A", "Uneven stack dimensions need explicit padding.")
    if name in {"TAKE", "DROP"}:
        fx._arity(name, args, 2, 3)
        rows = fx._matrix(args[0])
        height = _slice(args[1], name == "DROP")
        width = _slice(args[2], name == "DROP") if len(args) > 2 else slice(None)
        return _area(r[width] for r in rows[height])
    if name in {"TRANSPOSE", "ANCHORARRAY"}:
        fx._arity(name, args, 1)
        if name == "ANCHORARRAY":
            if not isinstance(args[0], fx.Area):
                raise fx.FormulaError("#REF!", "Spill reference needs a verified rectangular output.")
            return args[0]
        return _area(zip(*fx._matrix(args[0])))
    if name == "UNIQUE":
        fx._arity(name, args, 1, 3)
        columns = len(args) > 1 and _flag(args[1])
        once = len(args) > 2 and _flag(args[2])
    else:
        fx._arity("SORT", args, 1, 4)
        columns = len(args) > 3 and _flag(args[3])
    source = fx._matrix(args[0])
    rows = list(zip(*source)) if columns else list(source)
    if name == "UNIQUE":
        keys = [tuple(("blank",) if isinstance(v, fx.Blank) else fx._key(v) for v in row) for row in rows]
        counts = Counter(keys)
        seen = set()
        result = []
        for key, row in zip(keys, rows):
            if key not in seen and (not once or counts[key] == 1):
                result.append(row)
                seen.add(key)
    else:
        index = fx._integer(args[1]) if len(args) > 1 else 1
        direction = fx._integer(args[2]) if len(args) > 2 else 1
        if not 1 <= index <= len(rows[0]) or direction not in (-1, 1):
            raise fx.FormulaError("#VALUE!", "Invalid SORT index or order.")
        def compare(a, b):
            x, y = a[index-1], b[index-1]
            return _compare(ev, x, y, direction)
        result = sorted(rows, key=cmp_to_key(compare))
    return _area(zip(*result) if columns else result)


def elementwise(a, b, calculate):
    left, right = fx._matrix(a), fx._matrix(b)
    rows, cols = max(len(left), len(right)), max(len(left[0]), len(right[0]))
    _size(rows, cols)
    if any(len(m) not in (1, rows) or len(m[0]) not in (1, cols) for m in (left, right)):
        raise fx.FormulaError("#VALUE!", "Incompatible array shapes.")
    return _area([calculate(left[r % len(left)][c % len(left[0])], right[r % len(right)][c % len(right[0])])
                  for c in range(cols)] for r in range(rows))


def outer_function(formula):
    """Identify a single outer Excel call, excluding arithmetic around it."""
    from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
    try:
        tokens = [t for t in Tokenizer(normalize(formula)).items if t.type != "WSPACE"]
    except (ValueError, TokenizerError, IndexError):
        return None
    if not tokens or tokens[0].type != "FUNC" or tokens[0].subtype != "OPEN":
        return None
    depth = 0
    for i, t in enumerate(tokens):
        depth += int(t.subtype == "OPEN") - int(t.subtype == "CLOSE")
        if depth <= 0:
            return function_name(tokens[0].value[:-1]) if depth == 0 and i == len(tokens) - 1 else None
    return None


def single_reduction(cell):
    """An explicit, single-cell matrix with a scalar outer reduction.

    Check the full call boundary, not just a function occurring inside the
    formula. A multi-cell declaration must never shrink to fit a scalar.
    """
    attrs = cell.get("formula_attributes", {})
    ref = attrs.get("ref", "")
    if attrs.get("t") != "array" or not ref or set(attrs) - {"t", "ref", "aca", "ca"}:
        return False
    anchor = ref.partition(":")[0]
    if ref not in (anchor, anchor + ":" + anchor) or cell.get("address", anchor) != anchor:
        return False
    return outer_function(cell["formula"]) in fx.AGGREGATES | {"SUMPRODUCT", "ROWS", "COLUMNS"}


def declared(cell):
    attrs = cell.get("formula_attributes", {})
    if attrs.get("t") != "array" or not attrs.get("ref") or set(attrs) - {"t", "ref", "aca", "ca"}:
        return None
    from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
    try:
        tokens = Tokenizer(normalize(cell["formula"])).items
    except (ValueError, TokenizerError, IndexError):
        return None
    if not any(t.type == "FUNC" and t.subtype == "OPEN" and function_name(t.value[:-1]) in FUNCTIONS
               for t in tokens) and not single_reduction(cell):
        return None
    return attrs["ref"]


def literal_sequence(anchor, formula):
    """Derive only exact literal dimensions. Never compute dependent inputs at planning time."""
    from .workbooks import coordinates
    match = re.fullmatch(r"=\s*(?:_xlfn\.)?SEQUENCE\(\s*([1-9][0-9]{0,6})"
                         r"(?:\s*,\s*([1-9][0-9]{0,4})?(?:\s*,[^()]*)?)?\s*\)\s*", formula, re.I)
    if not match:
        return None
    rows, cols = int(match[1]), int(match[2] or 1)
    if rows * cols > LIMIT:
        return None
    top, left = coordinates(anchor)
    bottom, right = top + rows - 1, left + cols - 1
    if bottom <= 1048576 and right <= 16384:
        return top, left, bottom, right
    return None


def positions(anchor, area):
    from .workbooks import bounds, address
    a, b, c, d = bounds(area)
    if anchor != address(a, b) or area not in (anchor, anchor + ":" + address(c, d)):
        raise ValueError("Invalid spill anchor or extent.")
    _size(c-a+1, d-b+1)
    return [address(r, col) for r in range(a,c+1) for col in range(b,d+1)]


def geometry(sheet, tables, anchor, area):
    from .workbooks import bounds
    cells = {c['address']: c for c in sheet['cells']}
    cell = cells[anchor]
    old = declared(cell)
    if single_reduction(cell) and area != old:
        raise ValueError("A one-cell array reduction cannot change its declared range.")
    if not cell.get("formula") or (cell.get("formula_attributes") and not old):
        raise ValueError("Only eligible template formulas may spill.")
    previous = set(positions(anchor, old)) if old else set()
    current = positions(anchor, area)
    reserved = sheet["merged_ranges"] + [t["range"] for t in tables if t["sheet"] == sheet["name"]]
    reserved += [c["formula_attributes"]["ref"] for pos, c in cells.items()
                 if pos != anchor and c.get("formula_attributes", {}).get("ref")]
    for extent in {area, old} - {None}:
        a,b,c,d = bounds(extent)
        for block in reserved:
            e,f,g,h = bounds(block)
            if a <= g and e <= c and b <= h and f <= d:
                raise ValueError(f"#SPILL! Blocked by occupied range {block}.")
    for pos in sorted(previous.union(current) - {anchor}):
        target = cells.get(pos, {})
        if target.get("formula") or (pos not in previous and (
                target.get("value") is not None or target.get("data_type") == "inlineStr")):
            raise ValueError(f"#SPILL! Blocked by existing cell {pos}.")
    return current, sorted(previous.difference(current))


def check_writes(template_path, writes):
    """Reject partial rectangles even if the caller bypassed the final ledger."""
    groups = {}
    for w in writes:
        if 'spill_anchor' in w or 'spill_range' in w:
            groups.setdefault((w['sheet'],w['spill_anchor']), {})[w['cell']] = w
    if not groups:
        return
    from .workbooks import inspect_template
    snapshot = inspect_template(template_path)
    for (sheet, anchor), group in groups.items():
        page = next(s for s in snapshot['sheets'] if s['name'] == sheet)
        w = group.get(anchor, {})
        if w.get('kind') != 'formula' or 'cached_value' not in w or not declared({
            'formula_attributes': {'t':'array', 'ref':w.get('spill_range')}, 'formula':w['value']
        }):
            raise ValueError("Dynamic formula anchor missing from publication.")
        area = w['spill_range']
        current, stale = geometry(page, snapshot['metadata']['tables'], anchor, area)
        if set(group) != set(current).union(stale) or any(row.get('spill_range') != area for row in group.values()):
            raise ValueError("Incomplete or inconsistent spill publication.")
        for pos in current[1:]:
            if group[pos]['kind'] != 'value' or group[pos]['value'] is None:
                raise ValueError("Invalid spill follower.")
        for pos in stale:
            if group[pos]['kind'] != 'value' or group[pos]['value'] is not None:
                raise ValueError("Stale spill followers must be cleared.")
