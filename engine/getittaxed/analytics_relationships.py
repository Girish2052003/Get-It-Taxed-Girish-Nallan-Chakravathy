"""Resolve acyclic chains of complete many-to-one business lookups.

Only shared headings and the established role aliases can provide keys. Fields
from a completed step may supply the next key. Every materialized value must
survive a second reconstruction from the individual lookup rows.
"""
from __future__ import annotations

from collections import Counter
from hashlib import sha256

from .analytics_input import _mapping, _MEASURES, missing, normalize, roles_for


def _key(row, columns):
    return tuple((type(row.fields[c]), row.fields[c]) for c in columns)


def _fact_digest(records, columns):
    """Commit to every unchanged primitive and its type without copying the table."""
    digest = sha256()
    for row in records:
        values = [(type(row.fields[c]).__name__, row.fields[c]) for c in columns]
        encoded = repr((row.ref, values)).encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.digest()


def _index(lookup, mapped):
    index = {}
    for row in lookup.records:
        key = _key(row, mapped)
        if any(missing(value) for _, value in key) or key in index:
            raise ValueError(f"{lookup.info['path']}: duplicate or missing lookup key. Multiplication is unsafe.")
        index[key] = row
    return index


def _apply(base, lookup, mapped, index, sources, step):
    extras = [column for column in lookup.columns if column not in mapped]
    used = Counter()
    for row in base.records:
        match = index.get(_key(row, mapped.values()))
        if match is None:
            raise ValueError(f"{row.ref}: missing lookup key in {lookup.info['path']}")
        row.fields.update((c, match.fields[c]) for c in extras)
        row.links.append(match.ref)
        used[match.ref] += 1
    base.columns.extend(extras)
    lookup.info.update(kind="lookup", keys=mapped, cardinality="many-to-one", matched=len(used),
                       unmatched=len(index) - len(used), joined_lines=sum(used.values()),
                       step=step, inputs={k: sources[col] for k, col in mapped.items()},
                       added_fields=extras)
    for c in extras:
        sources[c] = lookup.info["id"]


def _verify(base, ordered, original_rows, original_columns, original_digest):
    """Rebuild each relation back to front using the untouched lookup tables."""
    if tuple(r.ref for r in base.records) != original_rows or len(set(original_rows)) != len(original_rows):
        raise ArithmeticError("Lookup changed the fact population")
    if _fact_digest(base.records, original_columns) != original_digest:
        raise ArithmeticError("Lookup changed original fact values")
    if any(len(row.links) != len(ordered) for row in base.records):
        raise ArithmeticError("Lookup evidence must contain one match per step")
    origins = dict.fromkeys(original_columns, "facts")
    for step, lookup in enumerate(ordered):
        info = lookup.info
        mapped = info["keys"]
        extras = [c for c in lookup.columns if c not in mapped]
        # Independent index in reverse column and row order. Never form a
        # delimiter-joined identity, coerce a numeric string or drop a scope.
        fields = list(reversed(list(mapped)))
        by_key = {}
        for source in reversed(lookup.records):
            key = tuple((type(source.fields[c]), source.fields[c]) for c in fields)
            if key in by_key or any(missing(v) for _, v in key):
                raise ArithmeticError("Independent lookup uniqueness check failed")
            by_key[key] = source
        if (len({s.ref for s in lookup.records}) != len(by_key)
                or extras != info["added_fields"] or info["step"] != step + 1
                or any(c in origins for c in extras)
                or info["inputs"] != {k: origins.get(v) for k, v in mapped.items()}):
            raise ArithmeticError("Lookup source identities or step changed")
        for c in extras:
            origins[c] = info["id"]
        seen = {}
        scopes = [base.roles[role] for role in ("company", "branch") if role in base.roles]
        for row in reversed(base.records):
            key = tuple((type(row.fields[mapped[k]]), row.fields[mapped[k]]) for k in fields)
            source = by_key.get(key)
            if (source is None or row.links[step] != source.ref or
                    any(type(row.fields[c]) is not type(source.fields[c]) or
                        row.fields[c] != source.fields[c] for c in extras)):
                raise ArithmeticError("Independent lookup evidence or linked values disagree")
            # A global master cannot be inferred merely because the same
            # printed identifier occurs in two different business scopes.
            scope = tuple((type(row.fields[c]), row.fields[c]) for c in scopes)
            if any(missing(v) for _, v in scope) or seen.setdefault(source.ref, scope) != scope:
                raise ValueError(f"{source.ref}: ambiguous company or branch scope for a lookup. "
                                 "Supply scoped keys or separate the source files.")
        if (info["matched"], info["unmatched"], info["joined_lines"]) != (
                len(seen), len(by_key) - len(seen), len(original_rows)):
            raise ArithmeticError("Independent lookup cardinality check failed")


def enrich(base, tables, metric, overrides, warnings):
    pending = [t for t in tables if t.info.get("kind") != "facts"]
    if not pending:
        return
    original_rows = tuple(r.ref for r in base.records)
    original_columns = tuple(base.columns)
    original_digest = _fact_digest(base.records, original_columns)
    fact_date = base.roles.get("date")
    sources = dict.fromkeys(base.columns, "facts")
    ordered = []
    while pending:
        # Prefer the largest available composite. A table sharing only the
        # company field can require a second key from a different master.
        # Sorting by logical headings avoids any dependency on file order.
        candidates = []
        blocked = []
        for table in pending:
            mapped = _mapping(base, table)
            if not mapped:
                continue
            if len(mapped) == len(table.columns):
                raise ValueError(f"{table.info['path']}: no new lookup fields. "
                                 "Conflicting or redundant master relationships need review.")
            protected = {metric, *(base.roles.get(role) for role in _MEASURES | {"average_inventory"})}
            if set(mapped.values()) & protected:
                raise ValueError(f"{table.info['path']}: a measure cannot be a lookup key")
            signature = tuple(sorted(normalize(k) for k in table.columns))
            candidates.append((-len(mapped), signature, table, mapped))
        for _, _, table, mapped in sorted(candidates, key=lambda x: x[:2]):
            try:
                index = _index(table, mapped)
            except ValueError as exc:
                # A non-unique partial composite can acquire additional keys
                # later. No lookup is used until its full key is complete.
                blocked.append(str(exc))
                continue
            _apply(base, table, mapped, index, sources, len(ordered) + 1)
            base.roles = roles_for(base.columns, overrides)
            ordered.append(table)
            pending.remove(table)
            warnings.append(f"Matched {table.info['id']} on {', '.join(mapped)}. Check the relationship and its scope.")
            break
        else:
            if blocked:
                raise ValueError(blocked[0])
            raise ValueError("Cannot establish a compatible partition or keyed relationship. "
                             "Supply complete shared fields linking every lookup to the facts.")
    if "date" not in overrides:
        if fact_date:
            base.roles["date"] = fact_date
        elif base.roles.pop("date", None):
            warnings.append("A date from a master is not automatically used as the transaction date. "
                            "Choose date_column to use that time basis explicitly.")
    _verify(base, ordered, original_rows, original_columns, original_digest)


def evidence(records, tables):
    """Include the exact lookup row for each selected fact, including repeats."""
    ordered = sorted((t.info for t in tables if t.info.get("kind") == "lookup"), key=lambda info: info["step"])
    if not ordered:
        return []
    return [{"fact_row": row.ref, "step": info["step"], "lookup": info["id"], "matched_row": ref}
            for row in records for info, ref in zip(ordered, row.links, strict=True)]
