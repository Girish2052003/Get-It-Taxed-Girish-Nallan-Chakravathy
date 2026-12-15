"""Authenticated, session-local reuse of deterministic compiler work only.

Each new invocation independently captures all inputs, discovers all requirements,
checks grounding and executes and verifies every task. Only pre-repair compiler
fragments can cross a run boundary. A cache miss is always a cold compilation.
"""
from __future__ import annotations

from collections import defaultdict, deque
import copy
import hmac
import json
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..config import atomic_json
from ..number_formats import SnapshotNumberFormats
from ..contracts import fingerprint
from .compiler import COMPILER_CONTRACT, _filter_reference, _plain_operand, _schema_fields, _selection_leaves
from .language import RuleError
from .source_binding import SourceBinder, approved_labels, scoped_guidance


def _family(record):
    keys = ("execution_mode", "engine_version", "template_path", "source_path",
            "extra_source_paths", "include_hidden_sources", "intelligence_config",
            "intelligence_namespace_available", "settings", "review_context", "demonstration")
    family = {key: record.get(key) for key in keys}
    if record.get("first_row_headings") is True:
        family["first_row_headings"] = True
    settings = family.get("settings") or {}
    if settings.get("worker_selection") == "automatic":
        # A new hardware observation controls scheduling, not compiler inputs.
        # Keep each run's exact limit in its own immutable execution record.
        family["settings"] = {k: v for k, v in settings.items() if k != "max_workers"}
    return fingerprint([COMPILER_CONTRACT, family])


def _read(path):
    if path.is_symlink() or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Unsafe or oversized revision artifact")
    return json.loads(path.read_bytes())


def _descendants(tasks, changed):
    children = defaultdict(set)
    for task in tasks.values():
        for parent in task["depends_on"]:
            children[parent].add(task["id"])
    queue = deque(changed)
    while queue:
        for child in children[queue.popleft()] - changed:
            changed.add(child)
            queue.append(child)
    return changed


class RevisionCache:
    def __init__(self, directory, record, session_key):
        self.directory = directory
        self.family = _family(record)
        self.pointer = directory.parent.parent / "revision-index" / (self.family + ".json")
        self.key = session_key
        self.parent = None
        self.reused = set()
        self.reads = defaultdict(set)
        self.fragments = {}
        self.previous = {}

    def _tag(self, data):
        return hmac.digest(self.key, fingerprint(data).encode("ascii"), "sha256").hex()

    def _load(self):
        try:
            pointer = _read(self.pointer)
            ident = pointer["run_id"]
            if not re.fullmatch("[a-f0-9]{32}", ident) or ident == self.directory.name:
                return
            prior = self.directory.parent / ident
            if prior.is_symlink():
                return
            data = _read(prior / "revision-fragments.json")
            if (not hmac.compare_digest(self._tag(data), pointer["tag"])
                    or data["family"] != self.family or data["run_id"] != ident):
                return
            record = _read(prior / "run.json")
            if (record.get("status") != "verified" or record["run_id"] != ident
                    or _family(record) != self.family or record.get("imported_plan_path")
                    or fingerprint(_read(prior / "plan.json")) != data["plan_sha256"]):
                return
            self.parent = ident
            self.previous = data["nodes"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return

    def _source_key(self, intent, requirement):
        # A plain one-field scalar has a useful negative dependency. A table
        # rejected on its very first binding contributes neither rows nor a
        # binding receipt. Recheck that rejection against *every* new table.
        # Named populations can carry exclusion receipts. Joins, compound
        # rules and tables always depend on the complete catalogue.
        field = intent.get("field")
        if (intent.get("kind") != "aggregate" or not field or requirement.get("output_columns")
                or any(intent.get(key) for key in ("source", "definitions", "joins", "filters",
                        "where", "having", "having_where", "group_by", "deduplicate_by"))
                or not _plain_operand(field, self.schema)):
            return self.catalogue
        selected = []
        for table, digest, candidate in self.tables:
            try:
                self.binder.bind_field(field, table, intent.get("aliases"))
            except RuleError as error:
                if error.category == "missing":
                    continue
            finally:
                self.binder.receipts.clear()
            selected.append((digest, candidate))
        # One qualifying table has no relative ordering. Its ranking receipt
        # is refreshed even when the candidate's position changes.
        bound = selected[0][1] if len(selected) == 1 else selected
        return fingerprint([self.catalogue_context, bound])

    def _signature(self, ident, reads):
        snapshot = [(sheet, address, self.cells.get((sheet, address)), (sheet, address) in self.targets)
                    for sheet, address in sorted(reads)]
        return fingerprint([self.inputs[ident], snapshot])

    def prepare(self, planner, template, inventory, scope, grouped, originals, issues):
        self._load()
        self.cells = originals
        formulas = {key for key, cell in originals.items() if cell.get("formula")}
        self.targets = set(grouped) | formulas
        names = [sheet["name"] for sheet in template["sheets"]]
        metadata = template.get("metadata", {})
        # Formula cells outside a table anchor can depend on its dynamic
        # extent. Rebind formulas conservatively on tabular worksheets.
        dynamic_owners = (any(r["metric"] == "table" for reqs in grouped.values() for r in reqs)
                          or any(i.get("group_by") or i.get("kind") == "table"
                                 for i in planner._discovery.intents.values()))
        resolution = fingerprint([names, metadata.get("defined_names"), metadata.get("tables"), dynamic_owners])
        formats = {sheet["name"]: SnapshotNumberFormats(sheet, metadata.get("number_formats", {}))
                   for sheet in template["sheets"]}
        guidance = scoped_guidance(planner._guidance, scope)
        self.binder = SourceBinder(inventory, scope, guidance=guidance, advice=planner._advice, cancel=planner.cancel)
        self.schema = _schema_fields(inventory, {}, guidance)
        # Multiple sources share a physical SQLite shard. Its filesystem path
        # and checksum change together. Bind each source's original content,
        # parser version, metadata, member and effective candidate order.
        rankings = self.binder.rankings
        self.tables = []
        for table in inventory.get("tables", []):
            evidence = {k: v for k, v in table.items() if k not in {"data_path", "index_sha256"}}
            rank = rankings.get(table["id"])
            order = rank if rank is not None else len(rankings)
            digest = fingerprint(evidence)
            self.tables.append((table, fingerprint([digest, rank, order]), fingerprint([digest, rank is not None])))
        self.catalogue_context = fingerprint([sorted(self.schema), approved_labels(guidance),
            inventory.get("errors"),
            sorted({item.get("status") or "" for item in inventory.get("files", [])})])
        self.catalogue = fingerprint([self.catalogue_context, [digest for _, digest, _ in self.tables]])
        common = fingerprint([scope, issues, names])
        self.inputs = {}
        dirty = set()
        for key in sorted(self.targets):
            planner._active()
            ident = "!".join(key)
            reqs = grouped.get(key, [])
            intent = planner._discovery.intents.get(key, {})
            if key in formulas:
                extra = [resolution, originals[key]]
                if dynamic_owners:
                    dirty.add(ident)
            else:
                extra = [intent]
                # Include effective inherited styles as well as direct cell
                # formats. Unrelated formatting edits need no recompilation.
                row, col = coordinate_to_tuple(key[1])
                for i, out in enumerate(reqs[0].get("output_columns", [])):
                    address = get_column_letter(col + out.get("column_offset", i)) + str(row)
                    extra.append(formats[key[0]].fields(address))
                if intent.get("kind") != "expression":
                    extra.append(self._source_key(intent, reqs[0]))
                if intent.get("kind") == "approved_method" or not intent:
                    extra.append(fingerprint(guidance))
                for selection in [intent, *intent.get("source_selections", {}).values()]:
                    for clause in _selection_leaves(selection):
                        if ref := clause.get("value_cell"):
                            try:
                                ref = _filter_reference(template, ref, key[0])
                            except RuleError:
                                # Recompile so a missing, invalid or ambiguous name
                                # cannot recover an earlier numeric parameter.
                                dirty.add(ident)
                                continue
                            if "name" in ref:
                                extra.append(ref)
                            extra.append(template.get("metadata", {}).get("date_system"))
                            sheet = ref["sheet"]
                            self.reads[ident].add((sheet, ref["cell"]))
                            if sheet in formats:
                                extra.append(formats[sheet].fields(ref["cell"]))
            self.inputs[ident] = fingerprint([common, reqs, extra])
            old = self.previous.get(ident)
            if not old or self._signature(ident, old["reads"]) != old["signature"]:
                dirty.add(ident)
        self.removed = set(self.previous) - self.inputs.keys()
        self.changed = dirty.copy()
        prior_tasks = {key: node["task"] for key, node in self.previous.items()}
        self.affected = _descendants(prior_tasks, dirty | self.removed)

    def restore(self, ident):
        if ident in self.affected or ident not in self.previous:
            return None
        node = self.previous[ident]
        self.reads[ident].update(map(tuple, node["reads"]))
        self.reused.add(ident)
        task = copy.deepcopy(node["task"])
        # Candidate order is bound above. Decision IDs describe the current
        # ranking action and may never be attributed to an earlier run.
        for binding in task.get("deterministic", {}).get("bindings", []):
            if "candidate_rank" in binding:
                binding["candidate_rank"] = self.binder.rankings[binding["table_id"]]
                binding["intelligence_decisions"] = copy.deepcopy(self.binder.intelligence_decisions)
        return task

    def retain(self, tasks):
        for task in tasks:
            ident = task["id"]
            self.fragments[ident] = copy.deepcopy(task)
            for ref in task["operation"].get("variables", {}).values():
                if isinstance(ref, dict) and "cell" in ref:
                    self.reads[ident].add((ref["sheet"], ref["cell"]))

    def publish(self, plan):
        nodes = {}
        for task in plan["tasks"]:
            ident = task["id"]
            if task["kind"] == "unresolved" or ident not in self.fragments:
                continue
            reads = sorted(self.reads[ident])
            nodes[ident] = {"signature": self._signature(ident, reads), "reads": reads,
                            "task": self.fragments[ident]}
        data = {"family": self.family, "run_id": self.directory.name,
                "plan_sha256": fingerprint(plan), "nodes": nodes}
        receipt = {"parent": self.parent, "removed": sorted(self.removed),
                   "direct_changes": sorted(self.changed),
                   "reused": sorted(self.reused), "replanned": sorted(self.inputs.keys() - self.reused),
                   "reused_results": 0, "plan_sha256": data["plan_sha256"]}
        atomic_json(self.directory / "deterministic-revision.json", receipt)
        try:
            atomic_json(self.directory / "revision-fragments.json", data)
            atomic_json(self.pointer, {"run_id": self.directory.name, "tag": self._tag(data)})
        except OSError:
            # Optional acceleration never weakens normal checkpoint obligations.
            pass
