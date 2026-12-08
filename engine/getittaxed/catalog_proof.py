"""Reconcile catalog membership and descriptors against retained indexed sources."""

import hashlib
import json

import duckdb

from .contracts import canonical
from .relation_schema import demand
from .sources import encoded, verify_inventory_integrity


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
    scanned = {}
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
        if database not in scanned:
            with duckdb.connect(database, read_only=True, config={"threads": 1}) as db:
                records = db.execute("SELECT table_no,details FROM catalog").fetchall()
            catalog = {ordinal: json.loads(detail) for ordinal, detail in records}
            demand(
                len(records) == len(catalog), "input_integrity", "Index repeats a physical catalog ordinal"
            )
            scanned[database] = catalog
        catalog = scanned[database]
        demand(
            members.keys() == catalog.keys(),
            "input_integrity",
            "Source has unaccounted indexed table partitions",
        )
        for ordinal, table in members.items():
            demand(
                all(table.get(k) == v for k, v in catalog[ordinal].items()),
                "input_integrity",
                "Catalog descriptor differs from the immutable source index",
            )
    return catalog_commitment(inventory)
