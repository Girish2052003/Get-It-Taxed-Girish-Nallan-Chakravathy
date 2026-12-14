"""Bounded, resumable source coverage and a private sparse text index.

This index only selects evidence to investigate. Its coverage receipt is separate
from the complete catalogue used by financial execution and verification.
"""
from __future__ import annotations

from collections import Counter
import json
import math
import random
import re
import time

from .store import FEATURE_VERSION, canonical, digest

INDEX_CONTRACT = 1


def spread_indices(size, count, epoch=0):
    """One rotating position in each population stratum; bounded memory."""
    if size <= 0 or count <= 0:
        return []
    count = min(size, count)
    return [start + (epoch % (end - start)) for start, end in
            ((i * size // count, (i + 1) * size // count) for i in range(count))]


def reservoir(values, limit, seed):
    """Uniform reservoir over a stream, retaining at most limit observations."""
    rng, selected, seen = random.Random(seed), [], 0
    for seen, value in enumerate(values, 1):
        if len(selected) < limit:
            selected.append(value)
        else:
            index = rng.randrange(seen)
            if index < limit:
                selected[index] = value
    return selected, seen


def _words(text):
    return Counter(re.findall(r"\w+", str(text).casefold())[:256])


def _member(table):
    return digest([INDEX_CONTRACT, FEATURE_VERSION, table.get("id"), table.get("sha256"),
                   table.get("index_version"), table.get("columns"),
                   table.get("row_count"), table.get("metadata", {})])


def _read_window(table, after, limit, *, seek=None):
    """Use the retained row store's validated read-only namespace and row index."""
    from ..source_store import _open_table
    if type(table.get("table_no")) is not int or table["table_no"] < 0:
        raise ValueError("Source table ordinal is invalid.")
    with _open_table(table) as (db, key):
        where, args = "table_no=?", [table["table_no"]]
        if key is not None:
            where += " AND member_key=?"
            args.append(key)
        if seek is not None:
            lower = db.execute("SELECT row_no FROM records WHERE " + where + " ORDER BY row_no LIMIT 1", args).fetchone()
            if lower is None:
                return []
            low = lower[0]
            high = db.execute("SELECT row_no FROM records WHERE " + where + " ORDER BY row_no DESC LIMIT 1", args).fetchone()[0]
            after = int(low + (high - low) * seek) - 1
        rows = db.execute("SELECT row_no,payload,location FROM records WHERE " + where +
                          " AND row_no>? ORDER BY row_no LIMIT ?", [*args, after, limit]).fetchall()
    result = []
    for row, values, evidence in rows:
        result.append({"row": row, "values": {**dict.fromkeys(table["columns"]), **json.loads(values)},
                       "evidence": {"path": table["path"], "sheet": table["sheet"], "row": row,
                                    "sha256": table["sha256"], **json.loads(evidence)}})
    return result


class SourceIndex:
    def __init__(self, store):
        self.store = store
        with store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS source_collections(
                    scope TEXT NOT NULL,collection TEXT NOT NULL,generation TEXT NOT NULL,
                    epoch INTEGER NOT NULL,contract INTEGER NOT NULL,feature_version INTEGER NOT NULL,
                    PRIMARY KEY(scope,collection));
                CREATE TABLE IF NOT EXISTS source_members(
                    scope TEXT NOT NULL,collection TEXT NOT NULL,table_id TEXT NOT NULL,
                    member TEXT NOT NULL,generation TEXT NOT NULL,payload TEXT NOT NULL,
                    PRIMARY KEY(scope,collection,table_id));
                CREATE TABLE IF NOT EXISTS source_items(
                    scope TEXT NOT NULL,collection TEXT NOT NULL,id TEXT NOT NULL,
                    table_id TEXT NOT NULL,member TEXT NOT NULL,payload TEXT NOT NULL,seen REAL NOT NULL,
                    PRIMARY KEY(scope,collection,id));
                CREATE TABLE IF NOT EXISTS source_terms(
                    scope TEXT NOT NULL,collection TEXT NOT NULL,term TEXT NOT NULL,
                    id TEXT NOT NULL,frequency INTEGER NOT NULL,
                    PRIMARY KEY(scope,collection,term,id));
                CREATE INDEX IF NOT EXISTS source_term_lookup ON source_terms(scope,collection,term);
                CREATE INDEX IF NOT EXISTS source_term_item ON source_terms(scope,collection,id);
                CREATE TABLE IF NOT EXISTS source_progress(
                    scope TEXT NOT NULL,collection TEXT NOT NULL,table_id TEXT NOT NULL,
                    member TEXT NOT NULL,last_row INTEGER NOT NULL,visited INTEGER NOT NULL,
                    complete INTEGER NOT NULL,PRIMARY KEY(scope,collection,table_id));
            """)

    @staticmethod
    def collection(inventory):
        return digest(["source-collection", str(inventory.get("root", ""))])

    def _begin(self, db, scope, inventory, protected_ids):
        collection = self.collection(inventory)
        generation = digest([inventory.get("sha256"), inventory.get("index_version"), INDEX_CONTRACT, FEATURE_VERSION])
        old = db.execute("SELECT * FROM source_collections WHERE scope=? AND collection=?",
                         (scope, collection)).fetchone()
        if old and protected_ids and (old["generation"] != generation or old["contract"] != INDEX_CONTRACT or old["feature_version"] != FEATURE_VERSION):
            protected = set(protected_ids)
            if any(row[0] in protected for row in db.execute("SELECT id FROM source_items WHERE scope=? AND collection=?", (scope, collection))):
                from .runtime import LearningInterrupted
                raise LearningInterrupted("A pinned source index generation cannot change during preparation.")
        if old and (old["contract"] != INDEX_CONTRACT or old["feature_version"] != FEATURE_VERSION):
            for name in ("source_members", "source_items", "source_terms", "source_progress"):
                db.execute("DELETE FROM " + name + " WHERE scope=? AND collection=?", (scope, collection))
            old = None
        epoch = old["epoch"] if old and old["generation"] == generation else 0
        db.execute("INSERT OR REPLACE INTO source_collections VALUES(?,?,?,?,?,?)",
                   (scope, collection, generation, epoch + 1, INDEX_CONTRACT, FEATURE_VERSION))
        return collection, generation, epoch

    def _put(self, db, scope, collection, table_id, member, item, protected_ids=()):
        encoded = canonical(item)
        old = db.execute("SELECT payload FROM source_items WHERE scope=? AND collection=? AND id=?",
                         (scope, collection, item["id"])).fetchone()
        if old is not None and item["id"] in protected_ids:
            return
        if old is None or old[0] != encoded:
            db.execute("INSERT OR REPLACE INTO source_items VALUES(?,?,?,?,?,?,?)",
                       (scope, collection, item["id"], table_id, member, encoded, time.time()))
            db.execute("DELETE FROM source_terms WHERE scope=? AND collection=? AND id=?",
                       (scope, collection, item["id"]))
            db.executemany("INSERT INTO source_terms VALUES(?,?,?,?,?)",
                           [(scope, collection, word, item["id"], count) for word, count in _words(item.get("text", "")).items()])
        else:
            db.execute("UPDATE source_items SET seen=? WHERE scope=? AND collection=? AND id=?",
                       (time.time(), scope, collection, item["id"]))

    def sample(self, inventory, *, scope, maximum, per_table, text_limit, config, row_builder, table_builder, file_builder,
               cancelled=None, protected_ids=()):
        """Rotate table strata and sequential windows, with reservoir and novel-row slots.

        A later-table/row probe prevents the first items monopolizing every run.
        Durable sequential cursors eventually cover each retained member when
        enough bounded passes are allowed. No partial pass claims full coverage.
        """
        started = time.monotonic()
        if not isinstance(protected_ids, (list, tuple, set)) or len(protected_ids) > config.get("source_index_max_items", 100000):
            raise ValueError("Protected source index identities exceed the explicit feature budget.")
        def check_cancel():
            if cancelled is not None and cancelled():
                from .runtime import LearningInterrupted
                raise LearningInterrupted("Optional source preparation yielded before committing its index chunk.")
        check_cancel()
        deadline = started + config.get("source_index_timeout_ms", 1000) / 1000
        with self.store.db() as db:
            collection, generation, epoch = self._begin(db, scope, inventory, protected_ids)
            files, tables = inventory.get("files", []), inventory.get("tables", [])
            file_positions = spread_indices(len(files), maximum, epoch)
            table_positions = spread_indices(len(tables), maximum, epoch)
            documents = [file_builder(files[position], position) for position in file_positions]
            chosen = [tables[position] for position in table_positions]
            if chosen:
                offset = epoch % len(chosen)
                chosen = chosen[offset:] + chosen[:offset]
            table_items = [table_builder(table) for table in chosen]
            rows, errors, scanned = [], [], 0
            budget = max(1, int(config.get("source_scan_rows", 4096)))
            active_tables = min(len(chosen), maximum)
            quota = max(1, min(per_table, maximum // max(1, active_tables)))
            db.execute("CREATE TEMP TABLE protected_source_items(id TEXT PRIMARY KEY)")
            db.executemany("INSERT OR IGNORE INTO protected_source_items VALUES(?)", [(identity,) for identity in protected_ids])
            for table, descriptor in zip(chosen, table_items):
                check_cancel()
                if time.monotonic() >= deadline:
                    break
                member, table_id = _member(table), str(table["id"])
                old = db.execute("SELECT member FROM source_members WHERE scope=? AND collection=? AND table_id=?",
                                 (scope, collection, table_id)).fetchone()
                if old and old[0] != member:
                    db.execute("DELETE FROM source_terms WHERE scope=? AND collection=? AND id IN "
                               "(SELECT id FROM source_items WHERE scope=? AND collection=? AND table_id=?)",
                               (scope, collection, scope, collection, table_id))
                    db.execute("DELETE FROM source_items WHERE scope=? AND collection=? AND table_id=?", (scope, collection, table_id))
                    db.execute("DELETE FROM source_progress WHERE scope=? AND collection=? AND table_id=?", (scope, collection, table_id))
                db.execute("INSERT OR REPLACE INTO source_members VALUES(?,?,?,?,?,?)",
                           (scope, collection, table_id, member, generation, canonical(descriptor)))
                self._put(db, scope, collection, table_id, member, descriptor, protected_ids)
                if scanned >= budget or len(rows) >= maximum or time.monotonic() >= deadline:
                    continue
                progress = db.execute("SELECT * FROM source_progress WHERE scope=? AND collection=? AND table_id=?",
                                      (scope, collection, table_id)).fetchone()
                after = progress["last_row"] if progress and progress["member"] == member else -1
                visited = progress["visited"] if progress and progress["member"] == member else 0
                was_complete = bool(progress and progress["complete"])
                take = min(max(quota * 2, 2), budget - scanned)
                try:
                    window = _read_window(table, after, take)
                    scanned += len(window)
                    reached_end = len(window) < take
                    if not was_complete:
                        visited += len(window)
                    last = window[-1]["row"] if window and not reached_end else -1
                    db.execute("INSERT OR REPLACE INTO source_progress VALUES(?,?,?,?,?,?,?)",
                               (scope, collection, table_id, member, last, visited, int(was_complete or reached_end)))
                    candidates = [row_builder(table, record) for record in window]
                    # Reserve an actual late probe on alternate epochs even
                    # when the quota is one. Previously the reservoir and
                    # novelty preference could discard every late probe.
                    # Sequential cursors still independently cover all rows.
                    probe_items = []
                    reserve_probe = epoch % 2 == 0
                    if scanned < budget:
                        seek = random.Random(digest([member, epoch, "population-probe"])).random()
                        if reserve_probe:
                            seek = 0.5 + seek / 2
                        probe = _read_window(table, -1, min(quota, budget - scanned), seek=seek)
                        scanned += len(probe)
                        probe_items = [row_builder(table, record) for record in probe]
                        candidates.extend(probe_items)
                    unique = {item["id"]: item for item in candidates}
                    capacity = min(quota, maximum - len(rows))
                    reserved = probe_items[0] if reserve_probe and probe_items and capacity else None
                    remaining = (item for item in unique.values() if reserved is None or item["id"] != reserved["id"])
                    selected, _ = reservoir(remaining, capacity - int(reserved is not None), digest([member, epoch]))
                    # Structural novelty may use only an unreserved slot. It
                    # must not erase the only late observation.
                    if selected and len(unique) > len(selected) + int(reserved is not None):
                        previous_features = {json.loads(row[0]).get("feature_signature") for row in db.execute(
                            "SELECT payload FROM source_items WHERE scope=? AND collection=? AND table_id=? LIMIT ?",
                            (scope, collection, table_id, maximum))}
                        novel = next((item for item in unique.values()
                                      if (reserved is None or item["id"] != reserved["id"])
                                      and item.get("feature_signature") not in previous_features), None)
                        if novel and novel["id"] not in {item["id"] for item in selected}:
                            selected[-1] = novel
                    if reserved is not None:
                        selected.append(reserved)
                    selected.sort(key=lambda item: item.get("row", 0))
                    rows.extend(selected)
                    for item in selected:
                        self._put(db, scope, collection, table_id, member, item, protected_ids)
                except Exception as exc:
                    check_cancel()
                    errors.append({"table_id": table_id, "reason": type(exc).__name__})
            maximum_stored = config.get("source_index_max_items", 100000)
            maximum_bytes = config.get("max_state_bytes", 8 * 1024 * 1024)
            # Bound retained feature payload bytes as well as record count.
            # SQLite pages/postings have additional storage overhead; this is
            # explicitly a feature-payload budget, not an OS disk-size claim.
            db.execute("WITH ranked AS (SELECT rowid,ROW_NUMBER() OVER (ORDER BY seen DESC,rowid DESC) AS position,"
                " SUM(length(CAST(payload AS BLOB))) OVER (ORDER BY seen DESC,rowid DESC) AS total_bytes "
                "FROM source_items WHERE scope=?) DELETE FROM source_items WHERE scope=? AND rowid IN "
                "(SELECT rowid FROM ranked WHERE position>? OR total_bytes>?) "
                "AND id NOT IN (SELECT id FROM protected_source_items)", (scope, scope, maximum_stored, maximum_bytes))
            db.execute("DELETE FROM source_terms WHERE scope=? AND NOT EXISTS "
                       "(SELECT 1 FROM source_items i WHERE i.scope=source_terms.scope AND i.collection=source_terms.collection AND i.id=source_terms.id)", (scope,))
            db.execute("DELETE FROM source_members WHERE scope=? AND NOT EXISTS "
                       "(SELECT 1 FROM source_items i WHERE i.scope=source_members.scope AND i.collection=source_members.collection "
                       "AND i.table_id=source_members.table_id)", (scope,))
            db.execute("DELETE FROM source_progress WHERE scope=? AND NOT EXISTS "
                       "(SELECT 1 FROM source_members m WHERE m.scope=source_progress.scope AND m.collection=source_progress.collection "
                       "AND m.table_id=source_progress.table_id)", (scope,))
            payload_bytes = db.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM source_items WHERE scope=?", (scope,)).fetchone()[0]
            current_members = db.execute("SELECT count(*) FROM source_members WHERE scope=? AND collection=? AND generation=?",
                                         (scope, collection, generation)).fetchone()[0]
            progress = db.execute("SELECT coalesce(sum(p.visited),0),coalesce(sum(p.complete),0) FROM source_progress p "
                                  "JOIN source_members m ON p.scope=m.scope AND p.collection=m.collection AND p.table_id=m.table_id "
                                  "AND p.member=m.member WHERE p.scope=? AND p.collection=? AND m.generation=?",
                                  (scope, collection, generation)).fetchone()
            indexed = db.execute("SELECT count(*) FROM source_items i JOIN source_members m "
                                 "ON i.scope=m.scope AND i.collection=m.collection AND i.table_id=m.table_id AND i.member=m.member "
                                 "WHERE i.scope=? AND i.collection=? AND m.generation=?", (scope, collection, generation)).fetchone()[0]
            check_cancel()
        available = sum(t.get("row_count", 0) for t in tables if type(t.get("row_count", 0)) is int)
        return {"documents": documents, "tables": table_items, "rows": rows,
                "sampling": {"method": "rotating_strata_stream_windows_reservoir_and_structural_novelty", "epoch": epoch,
                             "row_limit": maximum, "per_table_limit": per_table, "rows_examined": scanned,
                             "rows_selected": len(rows), "catalogue_rows": available, "catalogue_tables": len(tables),
                             "tables_examined": len(chosen), "metadata_tables_covered": current_members,
                             "cumulative_sequential_rows": progress[0], "tables_fully_scanned": progress[1],
                             "indexed_items": indexed, "scan_row_budget": budget,
                             "retained_feature_payload_bytes": payload_bytes, "feature_payload_byte_budget": maximum_bytes,
                             "coverage_retained_only": True,
                             "elapsed_ms": (time.monotonic() - started) * 1000,
                             "complete": current_members == len(tables) and progress[1] == len(tables) and not errors,
                             "read_errors": errors, "financial_population_changed": False,
                             "index_contract": INDEX_CONTRACT, "feature_version": FEATURE_VERSION}}

    def search(self, inventory, query, *, scope, maximum=32):
        """Return only postings admitted for the current hash/feature generation."""
        collection = self.collection(inventory)
        generation = digest([inventory.get("sha256"), inventory.get("index_version"), INDEX_CONTRACT, FEATURE_VERSION])
        terms = list(_words(query))[:32]
        if not terms:
            return []
        placeholders = ",".join("?" for _ in terms)
        with self.store.db() as db:
            matches = db.execute("SELECT i.payload,sum(t.frequency) AS score FROM source_terms t "
                "JOIN source_items i ON t.scope=i.scope AND t.collection=i.collection AND t.id=i.id "
                "JOIN source_members m ON i.scope=m.scope AND i.collection=m.collection AND i.table_id=m.table_id AND i.member=m.member "
                "WHERE t.scope=? AND t.collection=? AND m.generation=? AND t.term IN (" + placeholders + ") "
                "GROUP BY i.id ORDER BY score DESC,i.id LIMIT ?", [scope, collection, generation, *terms, maximum]).fetchall()
        return [{**json.loads(row[0]), "index_match_score": row[1]} for row in matches]
