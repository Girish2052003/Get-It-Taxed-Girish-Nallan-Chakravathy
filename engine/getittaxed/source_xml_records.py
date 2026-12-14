"""Streaming, namespace-preserving XML record evidence.

One root, one repeated record type, one invariant scalar schema. Unique nested
element paths and attributes are admitted without expanding repeated children
or discarding mixed content. External entities, DTDs and parser recovery are off.
"""
from collections import Counter
from itertools import chain

from lxml import etree

from .source_snapshots import RECORD_BYTES, UnsupportedSnapshot, _schema


def _segment(name):
    return name.replace("~", "~0").replace("/", "~1")


def _flatten(row):
    values, lines, paths = {}, {}, {}
    total = 0

    def add(name, value, path, node):
        nonlocal total
        if name in values:
            raise UnsupportedSnapshot("XML scalar paths collide or repeat within a record")
        total += len(name.encode("utf-8")) + len(value.encode("utf-8"))
        if total > RECORD_BYTES:
            raise UnsupportedSnapshot("One XML record exceeds the 16 MiB scalar evidence budget")
        values[name], lines[name], paths[name] = value, node.sourceline, path

    def visit(node, path, level):
        if level > 64:
            raise UnsupportedSnapshot("XML record nesting exceeds the bounded depth")
        if not isinstance(node.tag, str):
            raise UnsupportedSnapshot("XML record contains unresolved non-element content")
        for key, value in node.attrib.items():
            pointer = path + "/@" + _segment(key)
            add("xml-path:" + pointer, value, pointer, node)
        if len(node):
            if (node.text or "").strip() or any((child.tail or "").strip() for child in node):
                raise UnsupportedSnapshot("XML record contains mixed text and nested elements")
            names = Counter(child.tag for child in node)
            if any(count != 1 for count in names.values()):
                raise UnsupportedSnapshot("Repeated XML children need an explicit separate relationship, not an inferred row expansion")
            for child in node:
                if not isinstance(child.tag, str):
                    raise UnsupportedSnapshot("XML record contains unresolved non-element content")
                visit(child, path + "/" + _segment(child.tag), level + 1)
        elif level:
            # Keep legacy flat field spelling, including Clark namespace names.
            # Nested elements and attributes use reversible, distinct paths.
            name = node.tag if level == 1 else "xml-path:" + path
            add(name, node.text or "", path, node)
        elif (node.text or "").strip():
            raise UnsupportedSnapshot("Expected an XML record with named scalar fields")

    visit(row, "", 0)
    if not values:
        raise UnsupportedSnapshot("Expected at least one XML scalar field")
    return values, lines, paths


def _physical_records(events, root):
    """Release each completed record after its tail has actually been parsed."""
    depth, pending, number = 1, None, 0
    ended = False
    for event, node in events:
        if event == "start":
            if depth == 1 and pending is not None:
                if (pending.tail or "").strip() or (root.text or "").strip():
                    raise UnsupportedSnapshot("XML root contains mixed text outside records")
                number += 1
                yield number, pending
                root.remove(pending)
                pending.clear()
                pending = None
            depth += 1
            if depth > 66:
                raise UnsupportedSnapshot("XML record nesting exceeds the bounded depth")
        else:
            depth -= 1
            if depth == 1:
                pending = node
            elif depth == 0:
                if node is not root or (root.text or "").strip():
                    raise UnsupportedSnapshot("Expected an XML root containing only records")
                if pending is not None:
                    if (pending.tail or "").strip():
                        raise UnsupportedSnapshot("XML root contains mixed text outside records")
                    number += 1
                    yield number, pending
                    root.remove(pending)
                    pending.clear()
                    pending = None
                ended = True
    if not ended or depth != 0:
        raise ValueError("Incomplete XML root")
    if not number:
        raise UnsupportedSnapshot("Expected a nonempty XML record population")


def tables(path):
    with open(path, "rb") as stream:
        events = iter(etree.iterparse(stream, events=("start", "end"), resolve_entities=False,
                                     no_network=True, load_dtd=False, remove_comments=True,
                                     remove_pis=True, recover=False))
        first = next(events, None)
        if first is None:
            raise ValueError("Empty XML source")
        root = first[1]
        if root.getroottree().docinfo.doctype:
            raise UnsupportedSnapshot("XML record exports must not contain a DTD")
        if root.attrib:
            raise UnsupportedSnapshot("Root-level XML attributes need a separate explicit scope contract")
        physical = _physical_records(events, root)
        number, row = next(physical)
        record_tag = row.tag
        values, lines, paths = _flatten(row)
        names = list(values)
        metadata = _schema(names, "xmlrecords", root=root.tag, position="one-based record",
                           field_names="expanded XML names")
        structured = any(key.startswith("xml-path:") for key in names)
        if structured:
            metadata.update(xml_path_contract=1, xml_paths=paths)

        def records():
            for n, current in chain(((number, row),), physical):
                if current.tag != record_tag:
                    raise UnsupportedSnapshot("XML records must have one repeated named record type")
                vals, locations, pointers = _flatten(current)
                if set(vals) != set(names) or pointers != paths:
                    raise UnsupportedSnapshot("XML records must have the same unique scalar fields and paths")
                evidence = {"line": current.sourceline, "field_lines": locations}
                if structured:
                    evidence["xml_paths"] = pointers
                yield n, vals, evidence

        yield record_tag, names, metadata, records()
