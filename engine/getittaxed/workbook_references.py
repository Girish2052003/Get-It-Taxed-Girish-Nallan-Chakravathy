"""Resolve workbook-local named, structured and shared formula references.

Resolution returns only checked workbook coordinates or literal constants from
the hashed workbook. External workbooks, dynamic reference expressions and
relative defined-name definitions are deliberately not silently dereferenced.
"""
import re

from openpyxl.formula.translate import Translator


def _sheet(snapshot, name):
    matches = [s for s in snapshot['sheets'] if s['name'].casefold() == name.casefold()]
    if len(matches) != 1:
        raise ValueError('Formula reference has an unknown or ambiguous worksheet')
    return matches[0]['name']


def _structured(snapshot, value, sheet, cell):
    from .workbooks import bounds, address, coordinates

    prefix, _, suffix = value.partition('[')
    expression = '[' + suffix
    tables = snapshot.get('metadata', {}).get('tables', [])
    if prefix:
        matches = [t for t in tables if prefix.casefold() in {t['name'].casefold(), t.get('display_name', t['name']).casefold()}]
    else:
        if cell is None:
            raise ValueError('An unqualified table reference needs its originating cell')
        row, col = coordinates(cell)
        matches = [t for t in tables if t['sheet'].casefold() == sheet.casefold()
                   and bounds(t['range'])[0] <= row <= bounds(t['range'])[2]
                   and bounds(t['range'])[1] <= col <= bounds(t['range'])[3]]
    if len(matches) != 1:
        raise ValueError('Structured reference has an unknown or ambiguous table')
    table = matches[0]
    terms = re.findall(r'\[([^\[\]]+)\]', expression)
    residual = re.sub(r'\[[^\[\]]+\]', '', expression)
    if not terms or re.search(r'[^\[\],:@]', residual):
        raise ValueError('Unsupported structured-reference syntax')
    current = '@' in residual
    keywords, columns = [], []
    for term in terms:
        if term.startswith('@'):
            current = True
            term = term[1:]
        if term.startswith('#'):
            keywords.append(term.casefold())
        elif term:
            columns.append(term)
    if '#this row' in keywords:
        current = True
        keywords.remove('#this row')
    if len(keywords) > 1 or any(k not in {'#data', '#all', '#headers', '#totals'} for k in keywords):
        raise ValueError('Structured reference needs one supported table section')
    if current and keywords and keywords != ['#data']:
        raise ValueError('Current-row selector cannot include headers or totals')
    top, left, bottom, right = bounds(table['range'])
    headers, totals = table.get('header_rows', 1), table.get('total_rows', 0)
    first, last = top + headers, bottom - totals
    section = keywords[0] if keywords else '#data'
    if section == '#all':
        first, last = top, bottom
    elif section == '#headers':
        first, last = top, top + headers - 1
    elif section == '#totals':
        first, last = bottom - totals + 1, bottom
    if current:
        if cell is None:
            raise ValueError('Current-row structured reference needs its originating cell')
        row, _ = coordinates(cell)
        if not first <= row <= last or sheet.casefold() != table['sheet'].casefold():
            raise ValueError('Current-row structured reference is outside its table body')
        first = last = row
    if first > last:
        raise ValueError('Structured reference addresses an empty table section')
    if columns:
        names = [name.casefold() for name in table['columns']]
        try:
            positions = [names.index(name.casefold()) for name in columns]
        except ValueError as exc:
            raise ValueError('Structured reference names an unknown table column') from exc
        if len(positions) > 2 or (len(positions) == 2 and ':' not in residual):
            raise ValueError('Structured reference needs a single column or contiguous column span')
        if positions[0] > positions[-1]:
            raise ValueError('Structured column span is reversed')
        left, right = left + positions[0], left + positions[-1]
    area = address(first, left)
    if (first, left) != (last, right):
        area += ':' + address(last, right)
    return {'sheet': table['sheet'], 'range': area, 'table': table['name'], 'table_part': table['part']}


def resolve_formula_reference(snapshot, value, sheet, cell=None, _seen=()):
    from .workbooks import bounds

    if not isinstance(value, str) or not value or len(value) > 16000:
        raise ValueError('Invalid formula reference')
    if len(_seen) > 32:
        raise ValueError('Defined-name nesting exceeds resource budget')
    qualifier, sep, area = value.rpartition('!')
    if sep:
        if qualifier.startswith("'") and qualifier.endswith("'"):
            qualifier = qualifier[1:-1].replace("''", "'")
        if '[' in qualifier or ']' in qualifier or ':' in qualifier:
            raise ValueError('External and three-dimensional references require separate evidence bindings')
        sheet = _sheet(snapshot, qualifier)
    else:
        area = value
        sheet = _sheet(snapshot, sheet)
    coordinate = area.replace('$', '').upper()
    try:
        bounds(coordinate)
    except ValueError:
        pass
    else:
        return {'sheet': sheet, 'range': coordinate}
    if '[' in area:
        return _structured(snapshot, area, sheet, cell)
    names = snapshot.get('metadata', {}).get('defined_names', [])
    sheet_id = next(i for i, s in enumerate(snapshot['sheets']) if s['name'] == sheet)
    local = [n for n in names if str(n.get('local_sheet_id')) == str(sheet_id)
             and n.get('name', '').casefold() == area.casefold()]
    matches = local or [n for n in names if n.get('local_sheet_id') is None and n.get('name', '').casefold() == area.casefold()]
    if len(matches) != 1:
        raise ValueError('Unknown or ambiguous defined name: ' + area)
    definition = matches[0]
    key = definition.get('local_sheet_id'), definition['name'].casefold()
    if key in _seen:
        raise ValueError('Circular defined-name reference')
    raw = definition.get('text') or ''
    text = raw.removeprefix('=')
    provenance = {'name': definition['name'], 'definition': raw, 'local_sheet_id': definition.get('local_sheet_id')}
    if re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?', text):
        result = {'constant': text, 'data_type': 'n'}
    elif text.upper() in {'TRUE', 'FALSE'}:
        result = {'constant': text.upper() == 'TRUE', 'data_type': 'b'}
    elif re.fullmatch(r'"(?:[^"]|"")*"', text):
        result = {'constant': text[1:-1].replace('""', '"'), 'data_type': 's'}
    else:
        # Relative defined names require an authoring active-cell origin, which
        # Excel does not encode in the name itself. Do not invent that origin.
        coordinate_part = text.rpartition('!')[-1]
        if re.fullmatch(r'\$?[A-Za-z]{1,3}\$?[1-9][0-9]*(?::\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)?', coordinate_part):
            if not all(re.fullmatch(r'\$[A-Za-z]{1,3}\$[1-9][0-9]*', p) for p in coordinate_part.split(':')):
                raise ValueError('Relative defined names require their authoring origin')
            if '!' not in text and definition.get('local_sheet_id') is None:
                raise ValueError('A workbook-scoped cell definition requires an explicit worksheet')
        result = resolve_formula_reference(snapshot, text, sheet, cell, (*_seen, key))
    return {**result, 'definitions': [provenance, *result.get('definitions', [])]}


def expand_shared_formulas(sheet):
    from .workbooks import bounds, coordinates

    masters = {}
    for cell in sheet['cells']:
        attributes = cell.get('formula_attributes', {})
        if attributes.get('t') != 'shared' or not cell.get('formula', '').removeprefix('='):
            continue
        group = attributes.get('si')
        if group is None or group in masters:
            raise ValueError('Shared formula group lacks a unique master')
        masters[group] = cell
    for cell in sheet['cells']:
        attributes = cell.get('formula_attributes', {})
        if attributes.get('t') != 'shared':
            continue
        if set(attributes) - {'t', 'si', 'ref'}:
            cell['shared_formula_error'] = 'Unsupported shared formula attributes'
            continue
        master = masters.get(attributes.get('si'))
        try:
            if master is None:
                raise ValueError('Shared formula master is missing')
            top, left, bottom, right = bounds(master['formula_attributes'].get('ref', ''))
            row, col = coordinates(cell['address'])
            if not top <= row <= bottom or not left <= col <= right:
                raise ValueError('Shared formula cell is outside its master range')
            cell['formula_effective'] = Translator(master['formula'], origin=master['address']).translate_formula(cell['address'])
            cell['shared_master'] = master['address']
        except (ValueError, TypeError) as exc:
            cell['shared_formula_error'] = str(exc)
