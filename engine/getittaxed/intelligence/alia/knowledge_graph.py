"""Private evidence-backed relationship graph in the existing AICL database.

Graph edges describe observed structure and admitted learning lineage. Neither
an edge nor graph proximity approves a financial rule, entity join or amount.
Only trusted engine snapshots enter ``refresh``; the public interface queries
the graph and cannot assert that arbitrary records have been verified.
"""
from __future__ import annotations

import json
import re

from ..algorithms.common import tokens
from ..store import canonical, clean, digest, normalized, now


def fingerprint(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
        raise ValueError(name + " requires an actual SHA-256 commitment.")
    return value.lower()


class KnowledgeGraph:
    def __init__(self, store, *, evidence_allowed=None):
        self.store = store
        self.evidence_allowed = evidence_allowed or (lambda evidence, scope: True)
        with store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS alia_graph_nodes(
                    scope TEXT NOT NULL, branch TEXT NOT NULL, id TEXT NOT NULL,
                    collection TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(scope,branch,id));
                CREATE INDEX IF NOT EXISTS alia_graph_collection ON alia_graph_nodes(scope,branch,collection);
                CREATE TABLE IF NOT EXISTS alia_graph_edges(
                    scope TEXT NOT NULL, branch TEXT NOT NULL, id TEXT NOT NULL,
                    source TEXT NOT NULL, target TEXT NOT NULL, relation TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(scope,branch,id));
                CREATE INDEX IF NOT EXISTS alia_graph_adjacent ON alia_graph_edges(scope,branch,source,target);
                CREATE TABLE IF NOT EXISTS alia_graph_lineage(
                    scope TEXT NOT NULL, branch TEXT NOT NULL, object_id TEXT NOT NULL,
                    evidence_id TEXT NOT NULL, PRIMARY KEY(scope,branch,object_id,evidence_id));
                CREATE INDEX IF NOT EXISTS alia_graph_evidence ON alia_graph_lineage(scope,evidence_id);
                CREATE TABLE IF NOT EXISTS alia_graph_revocations(
                    scope TEXT NOT NULL,evidence_id TEXT NOT NULL,created_at TEXT NOT NULL,
                    PRIMARY KEY(scope,evidence_id));
            """)

    def refresh(self, scope, *, branch="", inventory=None, template=None, feedback=(), maximum=2048):
        branch = normalized(branch)
        if type(maximum) is not int or not 1 <= maximum <= 16384:
            raise ValueError("The graph node budget must be between one and 16384.")
        scope_key = scope["key"]
        nodes, edges, collections = {}, {}, set()
        approvals = {}
        source_hash = fingerprint(inventory["sha256"], "Source inventory") if inventory is not None else None
        template_hash = fingerprint(template["sha256"], "Template") if template is not None else None
        truncated = False

        def node(kind, key, label, evidence, collection, **metadata):
            nonlocal truncated
            identity = digest([scope_key, branch, kind, key, collection])
            if identity not in nodes and len(nodes) >= maximum:
                truncated = True
                return None
            evidence = sorted(set(map(str, evidence)))
            key = tuple(evidence)
            if key not in approvals:
                approvals[key] = self.evidence_allowed(evidence, scope)
            if not evidence or not approvals[key]:
                return None
            value = {"id": identity, "kind": kind, "label": str(label)[:512], "evidence_ids": evidence,
                     "branch": branch, "source_hash": source_hash, "template_hash": template_hash,
                     "metadata": clean(metadata, limit=16384), "current_evidence_validated": False,
                     "financial_authority": False}
            nodes[identity] = (collection, value)
            return identity

        def edge(left, right, relation, evidence):
            if not left or not right:
                return
            identity = digest([scope_key, branch, left, relation, right])
            edges[identity] = {"id": identity, "source": left, "target": right, "relation": relation,
                               "evidence_ids": sorted(set(map(str, evidence))), "financial_authority": False}

        if inventory is not None:
            if not isinstance(inventory.get("tables", []), list) or not isinstance(inventory.get("files", []), list):
                raise ValueError("Graph source discovery needs the engine's inventory contract.")
            collection = "source:" + digest(str(inventory.get("root", "")))
            collections.add(collection)
            source_evidence = "source:" + source_hash
            root = node("source_collection", source_hash, "Authorized source structure", [source_evidence], collection,
                        snapshot=source_hash, population_complete=not inventory.get("errors"))
            files = {}
            for entry in inventory.get("files", [])[:maximum]:
                if entry.get("sha256") is None:
                    continue  # Inaccessibility never becomes invented evidence.
                file_hash = fingerprint(entry["sha256"], "Source file")
                evidence = [source_evidence, "source-file:" + file_hash]
                identity = node("source_file", [entry.get("path"), file_hash], entry.get("path", "Source file"), evidence, collection,
                                sha256=file_hash, status=entry.get("status", "unknown"))
                files[str(entry.get("path", ""))] = (identity, evidence)
                edge(root, identity, "contains", evidence)
            for table in inventory.get("tables", [])[:maximum]:
                parent, evidence = files.get(str(table.get("path", "")), (None, [source_evidence]))
                table_id = str(table.get("id", ""))
                if not table_id:
                    continue
                columns = table.get("columns", [])
                if not isinstance(columns, list):
                    raise ValueError("A source schema needs a column list.")
                schema = [str(column.get("name", "")) if isinstance(column, dict) else str(column) for column in columns]
                current = node("source_schema", table_id, table.get("sheet") or table_id, evidence, collection,
                               table_id=table_id, columns=schema[:256], schema_sha256=digest(schema),
                               ownership_validated=False, population_is_complete=False)
                edge(parent or root, current, "has_schema", evidence)
                for position, column in enumerate(schema[:256]):
                    field = node("field", [table_id, position, column], column, evidence, collection,
                                 table_id=table_id, position=position, semantic_role="unresolved")
                    edge(current, field, "contains_field", evidence)
            truncated = truncated or len(inventory.get("files", [])) > maximum or len(inventory.get("tables", [])) > maximum

        if template is not None:
            collection = "template:" + digest(str(template.get("path", "")))
            collections.add(collection)
            evidence = ["template:" + template_hash]
            root = node("template", template_hash, "Current template structure", evidence, collection, snapshot=template_hash)
            for sheet in template.get("sheets", [])[:maximum]:
                sheet_name = str(sheet.get("name", ""))
                sheet_id = node("template_sheet", sheet_name, sheet_name, evidence, collection)
                edge(root, sheet_id, "contains_sheet", evidence)
                for cell in sheet.get("cells", [])[:maximum]:
                    # Preserve only structural text/formula roles, never a
                    # historical number presented as a reusable audit answer.
                    value = cell.get("value")
                    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                        continue
                    address = str(cell.get("address", ""))
                    current = node("template_text", [sheet_name, address], value, evidence, collection,
                                   sheet=sheet_name, cell=address, interpretation="unresolved",
                                   formula_present=bool(cell.get("formula")))
                    edge(sheet_id, current, "contains_instruction_candidate", evidence)

        collection = "feedback"
        collections.add(collection)
        for sample in list(feedback)[:maximum]:
            metadata = sample.get("metadata", {})
            if normalized(str(metadata.get("branch", branch))) != branch:
                continue
            evidence = [*sample.get("evidence_ids", []), "feedback:" + sample["id"]]
            outcome = node("observed_outcome", sample["id"], str(sample.get("capability", "Observed outcome")), evidence, collection,
                           feedback_id=sample["id"], group=sample["group"], source=sample.get("source"),
                           execution_mode=metadata.get("execution_mode", "unspecified"))
            run = node("audit_group", sample["group"], sample["group"], evidence, collection)
            edge(run, outcome, "yielded_observation", evidence)
            method_id = metadata.get("method_id")
            if isinstance(method_id, str) and method_id:
                method = node("audit_method", method_id, method_id, evidence, collection, approval_inherited=False)
                edge(outcome, method, "references_method", evidence)
            algorithms = metadata.get("algorithm_ids", [])
            if isinstance(algorithms, list):
                for algorithm_id in algorithms[:16]:
                    if not isinstance(algorithm_id, str):
                        continue
                    algorithm = node("algorithm", algorithm_id, algorithm_id, evidence, collection)
                    edge(outcome, algorithm, "observed_contribution", evidence)

        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            present = json.loads(db.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0])
            if not present.get("enabled", True) or any(normalized(present[key]) != scope[key] for key in ("organization_id", "user_id")):
                raise ValueError("The intelligence scope or collection permission changed during graph preparation.")
            # A stale snapshot cannot resurrect an explicitly revoked source.
            revoked = {row[0] for row in db.execute("SELECT evidence_id FROM alia_graph_revocations WHERE scope=?", (scope_key,))}
            valid = {identity for identity, (_, value) in nodes.items() if not revoked.intersection(value["evidence_ids"])}
            for collection in collections:
                removed = [row[0] for row in db.execute("SELECT id FROM alia_graph_nodes WHERE scope=? AND branch=? AND collection=?",
                                                       (scope_key, branch, collection))]
                self._remove(db, scope_key, branch, removed)
            for identity in sorted(valid):
                collection, value = nodes[identity]
                db.execute("INSERT OR REPLACE INTO alia_graph_nodes VALUES(?,?,?,?,?,?)",
                           (scope_key, branch, identity, collection, value["kind"], canonical(value)))
                db.executemany("INSERT OR IGNORE INTO alia_graph_lineage VALUES(?,?,?,?)",
                               [(scope_key, branch, identity, evidence) for evidence in value["evidence_ids"]])
            admitted_edges = []
            for identity, value in edges.items():
                if value["source"] not in valid or value["target"] not in valid or revoked.intersection(value["evidence_ids"]):
                    continue
                admitted_edges.append(identity)
                db.execute("INSERT OR REPLACE INTO alia_graph_edges VALUES(?,?,?,?,?,?,?)",
                           (scope_key, branch, identity, value["source"], value["target"], value["relation"], canonical(value)))
                db.executemany("INSERT OR IGNORE INTO alia_graph_lineage VALUES(?,?,?,?)",
                               [(scope_key, branch, identity, evidence) for evidence in value["evidence_ids"]])
        return {"status": "refreshed", "scope": scope_key, "branch": branch, "nodes": len(valid), "edges": len(admitted_edges),
                "bounded": truncated, "source_hash": source_hash, "template_hash": template_hash,
                "financial_authority": False, "summary": "Observed structures and admitted experience are available as evidence-linked guidance."}

    @staticmethod
    def _remove(db, scope, branch, identities):
        for identity in identities:
            edge_ids = [row[0] for row in db.execute("SELECT id FROM alia_graph_edges WHERE scope=? AND branch=? AND (source=? OR target=?)",
                                                    (scope, branch, identity, identity))]
            db.execute("DELETE FROM alia_graph_nodes WHERE scope=? AND branch=? AND id=?", (scope, branch, identity))
            db.execute("DELETE FROM alia_graph_edges WHERE scope=? AND branch=? AND (id=? OR source=? OR target=?)",
                       (scope, branch, identity, identity, identity))
            db.executemany("DELETE FROM alia_graph_lineage WHERE scope=? AND branch=? AND object_id=?",
                           [(scope, branch, value) for value in [identity, *edge_ids]])

    def query(self, scope, *, branch="", query="", node_ids=(), source_hash=None, template_hash=None, limit=32, depth=2):
        if type(limit) is not int or not 1 <= limit <= 256 or type(depth) is not int or not 0 <= depth <= 3:
            raise ValueError("Graph queries require a bounded result limit and depth.")
        if not isinstance(query, str) or len(query) > 4096 or not isinstance(node_ids, (list, tuple)) or len(node_ids) > 64:
            raise ValueError("Graph query text and seed identifiers must be bounded.")
        branch = normalized(branch)
        source_hash = fingerprint(source_hash, "Source") if source_hash else None
        template_hash = fingerprint(template_hash, "Template") if template_hash else None
        with self.store.db() as db:
            raw_nodes = db.execute("SELECT payload FROM alia_graph_nodes WHERE scope=? AND branch=? ORDER BY id LIMIT 16385",
                                   (scope["key"], branch)).fetchall()
            raw_edges = db.execute("SELECT payload FROM alia_graph_edges WHERE scope=? AND branch=? ORDER BY id LIMIT 32769",
                                   (scope["key"], branch)).fetchall()
            valid_feedback = {"feedback:" + row[0] for row in db.execute("SELECT id FROM feedback WHERE scope=? AND valid=1", (scope["key"],))}
        approvals = {}
        def valid_lineage(evidence):
            key = tuple(evidence)
            if key not in approvals:
                approvals[key] = (all(not value.startswith("feedback:") or value in valid_feedback for value in evidence)
                                  and self.evidence_allowed(evidence, scope))
            return approvals[key]
        nodes = {}
        for row in raw_nodes[:16384]:
            value = json.loads(row[0])
            if source_hash and value.get("source_hash") != source_hash or template_hash and value.get("template_hash") != template_hash:
                continue
            if not valid_lineage(value["evidence_ids"]):
                continue
            nodes[value["id"]] = value
        edges = [json.loads(row[0]) for row in raw_edges[:32768]]
        edges = [edge for edge in edges if edge["source"] in nodes and edge["target"] in nodes
                 and valid_lineage(edge["evidence_ids"])]
        words = set(tokens(query))
        scores = {identity: (2. if identity in node_ids else 0.) +
                  len(words.intersection(tokens(value["label"]))) / max(1, len(words)) for identity, value in nodes.items()}
        if words or node_ids:
            selected = {identity for identity, score in scores.items() if score > 0}
            frontier = selected.copy()
            for step in range(depth):
                next_frontier = set()
                for edge in edges:
                    for left, right in ((edge["source"], edge["target"]), (edge["target"], edge["source"])):
                        if left in frontier and right not in selected:
                            scores[right] = max(scores[right], scores[left] * .5)
                            next_frontier.add(right)
                selected.update(next_frontier)
                frontier = next_frontier
        else:
            selected = set(nodes)
        ordered = sorted(selected, key=lambda identity: (-scores[identity], identity))[:limit]
        population = set(ordered)
        return {"status": "available" if ordered else "insufficient_data", "scope": scope["key"], "branch": branch,
                "nodes": [{**nodes[identity], "retrieval_score": scores[identity]} for identity in ordered],
                "edges": [edge for edge in edges if edge["source"] in population and edge["target"] in population],
                "bounded": len(selected) > limit or len(raw_nodes) > 16384 or len(raw_edges) > 32768,
                "current_evidence_validated": False, "financial_authority": False,
                "summary": "Historical relationships require current ownership, period, semantics and evidence validation before use."}

    def invalidate(self, scope, evidence_ids):
        identifiers = sorted(set(map(str, evidence_ids)))
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            affected = set()
            for evidence in identifiers:
                db.execute("INSERT OR IGNORE INTO alia_graph_revocations VALUES(?,?,?)", (scope, evidence, now()))
                affected.update((row[0], row[1]) for row in db.execute(
                    "SELECT branch,object_id FROM alia_graph_lineage WHERE scope=? AND evidence_id=?", (scope, evidence)))
            for branch, identity in affected:
                self._remove(db, scope, branch, [identity])
        return {"graph_objects_invalidated": len(affected)}

    def forget(self, scope):
        with self.store.db() as db:
            for table in ("alia_graph_nodes", "alia_graph_edges", "alia_graph_lineage", "alia_graph_revocations"):
                db.execute("DELETE FROM " + table + " WHERE scope=?", (scope,))
        return {"status": "forgotten"}
