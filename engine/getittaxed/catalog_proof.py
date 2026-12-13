"""Reconcile catalog membership and descriptors against retained indexed sources."""

import hashlib
from collections import OrderedDict
from pathlib import Path

from .contracts import canonical
from .relation_schema import demand
from .sources import encoded, verify_inventory_integrity
from .source_store import BACKEND, member_key, read_catalog


def catalog_commitment(inv):
    # Preserve the exact canonical wire digest while avoiding a second complete
    # serialized catalog allocation (large inventories can exceed a gigabyte).
    digest = hashlib.sha256(b"[")
    for collection in (inv["tables"], inv["files"], inv["errors"]):
        digest.update(b"[")
        for i, item in enumerate(collection):
            if i:
                digest.update(b",")
            digest.update(canonical(item).encode())
        digest.update(b"],")
    digest.update(canonical(inv["sha256"]).encode())
    digest.update(b"]")
    return digest.hexdigest()


def verify_catalog(inventory):
    verify_inventory_integrity(inventory)
    sources = {f["path"]: f for f in inventory["files"]}
    by_file = {path: {} for path in sources}
    for table in inventory["tables"]:
        ordinal = table["table_no"]
        path = table["path"]
        demand(ordinal not in by_file[path], "input_integrity", "Catalog repeats a table ordinal")
        expected = hashlib.sha256(encoded([path, table["sha256"], ordinal]).encode()).hexdigest()
        demand(
            table["id"] == expected,
            "input_integrity",
            "Catalog table identity differs from source path, hash or ordinal",
        )
        by_file[path][ordinal] = table
    scanned = OrderedDict()
    for path, members in by_file.items():
        if not members:
            demand(
                sources[path]["status"] not in ("indexed", "text_only"),
                "input_integrity",
                "Indexed file lost all its catalog members",
            )
            continue
        databases = {t["data_path"] for t in members.values()}
        demand(len(databases) == 1, "input_integrity", "File members refer to different index databases")
        database = databases.pop()
        exemplar = next(iter(members.values()))
        if exemplar.get("index_backend") == BACKEND:
            reader = sources[path].get("detected_format", Path(path).suffix.lower())
            expected_member = member_key(sources[path]["sha256"], reader, inventory["index_version"])
            demand(all(table.get("index_member") == expected_member
                       and table.get("index_backend") == BACKEND
                       and table.get("index_version") == inventory["index_version"] for table in members.values()),
                   "input_integrity", "Source table namespace differs from its captured source and extraction version")
        else:
            demand(all(table.get("index_backend") == exemplar.get("index_backend")
                       and table.get("index_member") == exemplar.get("index_member")
                       and table.get("index_version") == exemplar.get("index_version") for table in members.values()),
                   "input_integrity", "Source table row-store declarations conflict")
        identity = (database, exemplar.get("index_backend"), exemplar.get("index_member"))
        if identity not in scanned:
            records = read_catalog(exemplar)
            catalog = dict(records)
            demand(
                len(records) == len(catalog), "input_integrity", "Index repeats a physical catalog ordinal"
            )
            scanned[identity] = catalog
            if len(scanned) > 256:
                scanned.popitem(last=False)
        else:
            scanned.move_to_end(identity)
        catalog = scanned[identity]
        demand(
            members.keys() == catalog.keys(),
            "input_integrity",
            "Source has unaccounted indexed table partitions",
        )
        for ordinal, table in members.items():
            demand(
                all(table.get(k) == v for k, v in catalog[ordinal].items()),
                "input_integrity",
                "Catalog descriptor differs from the captured source index",
            )
    return catalog_commitment(inventory)
