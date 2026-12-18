"""Measure the live app-control boundary without logging arguments, results or private paths.

Use --control-coverage on run_engine_checks.py to instrument an existing run, or
run this script with --output for a local control-only replay. A passing test
can call verified(name) after asserting a separate observable postcondition.
A mock, preview, refusal or attempted call is never a successful real action.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from functools import wraps
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT / "engine", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
# The CLI, unittest fixtures and Windows verifier can import the same hook.
for _alias in ("measure_control_coverage", "scripts.measure_control_coverage"):
    sys.modules.setdefault(_alias, sys.modules[__name__])

from getittaxed import __version__
from getittaxed.architecture import architecture_info
from getittaxed.control_catalog import OPERATIONS
from getittaxed.control_service import Control, ToolError
from getittaxed.service import Application
from scripts.source_identity import capture

LOCAL = {
    "updates.automatic.check": "Only the desktop initiates its required-update prompt. The existing paired fetch and install operations retain their original scope.",
    "assistant.connect": "Consent boundary. Issuing or replacing an earlier ZIP grant requires the local user. A connected client cannot authorize itself.",
    "assistant.pair": "Consent boundary. Only the local user can grant app control and financial sharing. Chat cannot create its own grant.",
    "assistant.chat.start": "Opening a new ChatGPT connection requires local approval.",
    "assistant.chat.configure": "Only the desktop user can change reconnection and duration settings.",
    "assistant.chat.pause": "Only the desktop user can pause this PC connection.",
    "assistant.chat.resume": "Only the desktop user may resume a paused ChatGPT connection.",
    "assistant.chat.restore": "Only the desktop can reopen a remembered connection with fresh local credentials.",
    "assistant.chat.status": "Only the desktop can inspect the status of an independent browser connection.",
    "assistant.chat.stop": "The local user controls the independent browser connection. A browser can close its own session.",
    "assistant.desktop": "Host state. The Windows window owns its actual pages, navigation lock and selection. Use desktop.status and navigation requests instead of asserting a fictitious UI state.",
    "intelligence.behavior.activity": "Host state. Only the desktop can report observed idle time. Letting a client forge inactivity would bypass background-work safeguards.",
    "intelligence.provisioning.configure": "Publisher trust. Choosing executable library suppliers changes the trust boundary. Review suppliers locally before using approved provisioning operations.",
}
_ACTIVE = None


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def verified(name):
    """Call only after an independent, asserted check of this operation in the current test."""
    if _ACTIVE is not None:
        _ACTIVE.confirm(name)


def inventory(root=ROOT):
    """Use the same dispatcher recognizer as the regression gate. Keep file-level provenance."""
    from engine.tests.test_control_catalog import _dispatch_methods, _desktop_requests
    engine, windows, controls = defaultdict(list), defaultdict(list), []
    for path in sorted((root / "engine/getittaxed").rglob("*.py"), key=lambda p:p.as_posix()):
        text = path.read_text(encoding="utf-8-sig")
        found = _dispatch_methods(text) if re.search(r"\bdef\s+dispatch\s*\(", text) else set()
        if path.name == "control_service.py":
            found.update(_dispatch_methods(text, "_invoke"))
        for name in found:
            engine[name].append(path.relative_to(root).as_posix())
    desktop = root / "desktop/GetItTaxed.Desktop"
    handlers = defaultdict(list)
    member = re.compile(r"^    (?:private|internal|public|protected) +", re.MULTILINE)
    for path in sorted(desktop.rglob("*"), key=lambda p:p.as_posix()):
        if path.suffix not in {".cs", ".xaml"} or {"bin","obj"}.intersection(path.relative_to(desktop).parts):
            continue
        text = path.read_text(encoding="utf-8-sig")
        relative = path.relative_to(root).as_posix()
        if path.suffix == ".cs":
            for name in _desktop_requests(text):
                windows[name].append(relative)
            # Record only literal calls within a named click handler. Following
            # arbitrary wrappers with regex would misattribute unrelated calls.
            for block in member.split(text)[1:]:
                found = re.match(r"(?:async +)?void +(\w+)\s*\(object\?? +\w+, +RoutedEventArgs\b", block)
                if found:
                    handlers[found[1]].append({"code":relative, "direct":sorted(_desktop_requests(block))})
        else:
            for handler in sorted(set(re.findall(r'\bClick\s*=\s*"([A-Za-z_]\w*)"', text))):
                controls.append({"handler":handler, "source":relative})
    for item in controls:
        item["definitions"] = handlers[item["handler"]]
    # WPF button handlers may call wrappers, launch a native dialog or only
    # alter local state. Their count is never added to the RPC denominator.
    return dict(engine), dict(windows), controls


def probe(catalog):
    """Exercise pagination and every descriptor against four actual permission states."""
    grants = {"limited":(False,False), "full":(True,False), "paired":(True,True)}
    seen = {name:{} for name in catalog}
    with tempfile.TemporaryDirectory() as work, ExitStack() as cleanup:
        app = Application(Path(work)/"state")
        cleanup.callback(app.shutdown)
        for mode, (sharing, paired) in grants.items():
            grant = dict(full_control=True, confirmed=True, share_results=sharing, autonomous=paired)
            control = Control(app, grant, lambda: True)
            expected = {name for name,op in catalog.items() if op.effect != "local"
                        and (sharing or not op.private) and (paired or not getattr(op, "paired_only", False))}
            names = []
            offset = 0
            while offset is not None:
                page = control.call("search", {"offset":offset})
                require(page["total"] == len(expected), "Wrong search total for " + mode)
                names.extend(item["name"] for item in page["operations"])
                new = page["next_offset"]
                require(new is None or offset < new == len(names) <= len(expected), "Invalid pagination")
                offset = new
            require(names == sorted(expected), "Discovery policy mismatch for " + mode)
            for name,op in catalog.items():
                try:
                    spec = control.call("describe", {"operation":name})
                except ToolError:
                    require(name not in expected, "Visible operation refused: " + name)
                    seen[name][mode] = False
                else:
                    require(name in expected and spec["name"] == name and spec["effect"] == op.effect
                            and spec["inputSchema"] == op.schema, "Incorrect declaration for " + name)
                    seen[name][mode] = True
        blocked = Control(app, grant, lambda: False)
        for name in catalog:
            try:
                blocked.call("describe", {"operation":name})
            except ToolError:
                seen[name]["revoked"] = False
            else:
                raise ValueError("Revoked access accepted for " + name)
    return seen


def disposition(result, params, operation=""):
    """An acknowledged request is weaker than a verified effect."""
    if params.get("preview") is True:
        return "preview"
    if isinstance(result, dict):
        if result.get("status") in ("error","failed","denied","unavailable","unsupported","refused","missing_provenance","disabled") or any(
                result.get(k) is False for k in ("ok","success","passed","accepted","cancelled","valid")):
            return "negative_reply"
        if operation.endswith(".cancel") and result.get("cancel_requested") is False:
            return "negative_reply"
        if result.get("isError") is True or result.get("error"):
            return "negative_reply"
        if result.get("status",result.get("state")) in ("started","running","queued","pending","waiting","scheduled") or any(
                k in result for k in ("requested_page","requested_pace","requested","restart_required")):
            return "acknowledged"
    return "returned"


def simulated_fixture(test):
    """Do not count mocked execution or substitute providers as real service results."""
    method = getattr(test, getattr(test, "_testMethodName", ""), None)
    if re.search(r"simulat|mocked|fake.provider|stubbed", test.id()+" "+(getattr(method, "__doc__", "") or ""), re.I):
        return True
    # A raising network tripwire and temporary home redirection do not
    # supply app responses. Attribute other test-local patches conservatively.
    try:
        text = inspect.getsource(method) + "\n" + inspect.getsource(test.setUp)
    except (TypeError,OSError):
        return True
    return any(re.search(r"\b(?:patch(?:\.\w+)?|Mock|MagicMock)\s*\(", line) and
               "side_effect=AssertionError" not in line.replace(" ","") and
               'patch.object(Path,"home",return_value=' not in line.replace(" ","").replace("'", '"')
               for line in text.splitlines())


class Measurement:
    """Observe the normal call path. The current unittest is sequential, its pipe requests may use threads."""
    def __init__(self):
        self.stack = ExitStack()
        self.thread = threading.local()
        self.lock = threading.Lock()
        self.events = defaultdict(list)
        self.test = None
        self.fixture = False
        self.catalog = dict(OPERATIONS)
        self.dispatch = Application.dispatch

    def begin(self,test):
        self.test = test.id()
        self.fixture = None
        self.case = test

    def finish(self):
        self.test = self.case = None

    def confirm(self,name):
        with self.lock:
            for event in reversed(self.events.get(name, ())):
                if event["test"] == self.test:
                    require(event["outcome"] in ("returned","acknowledged"), "No positive outcome for " + name)
                    event["postcondition"] = True
                    return
            raise ValueError("No matching control call for " + name)

    def __enter__(self):
        global _ACTIVE
        require(_ACTIVE is None, "A coverage measurement is already active")
        _ACTIVE = self
        call, authorize, invoke = Control.call, Control._authorize, Control._invoke
        trace = self

        @wraps(authorize)
        def checked(self,*args,**kwargs):
            result = authorize(self,*args,**kwargs)
            event = getattr(trace.thread,"event",None)
            if event is not None:
                event["review"] = bool(result)
            return result

        @wraps(invoke)
        def invoked(self,*args,**kwargs):
            event = getattr(trace.thread,"event",None)
            if event is not None:
                event["invoked"] = True
            return invoke(self,*args,**kwargs)

        @wraps(call)
        def observed(self,tool,args):
            name = args.get("operation") if isinstance(args,dict) else None
            if (not trace.test or tool not in ("query","execute") or not isinstance(name,str)
                    or name not in trace.catalog or trace.catalog[name] is not OPERATIONS.get(name)):
                return call(self,tool,args)
            if trace.fixture is None:
                trace.fixture = simulated_fixture(trace.case)
            using_fake = (trace.fixture or type(self.app) is not Application or
                          getattr(self.app.dispatch, "__func__", None) is not trace.dispatch or
                          isinstance(self.app.__dict__.get("_launch"), Mock))
            caller = sys._getframe(1).f_globals.get("__name__")
            event = {"test":trace.test,"tool":tool,"paired":self._autonomous(),
                     "simulated":bool(using_fake),"invoked":False,"review":None,"postcondition":False,
                     "transport":{"getittaxed.control_pipe":"pipe", "getittaxed.chat_bridge":"loopback"}.get(caller, "direct")}
            prior = getattr(trace.thread,"event",None)
            trace.thread.event = event
            try:
                result = call(self,tool,args)
                event["outcome"] = disposition(result, args.get("parameters",{}), name)
                if not event["invoked"]:
                    event["simulated"] = True
                return result
            except Exception:
                event["outcome"] = "failed" if event["invoked"] else "refused"
                raise
            finally:
                trace.thread.event = prior
                with trace.lock:
                    trace.events[name].append(event)

        for attr, method in (("call",observed),("_authorize",checked),("_invoke",invoked)):
            self.stack.enter_context(patch.object(Control,attr,method))
        return self

    def __exit__(self,*args):
        global _ACTIVE
        _ACTIVE = None
        self.stack.close()

    def result_class(self,base):
        observer = self
        class MeasuredResult(base):
            def startTest(self,test):
                observer.begin(test)
                super().startTest(test)
            def stopTest(self,test):
                observer.finish()
                super().stopTest(test)
        return MeasuredResult


def summarize(events,passed):
    eligible = [e for e in events if e["test"] in passed]
    real = [e for e in eligible if not e["simulated"] and e["invoked"] and
            e["outcome"] in ("returned","acknowledged") and e["review"] is not None]
    return {"returned":bool(real),"checked":any(e["postcondition"] for e in real),
            "paired":any(e["paired"] for e in real),
            "reviewed":any(e["review"] for e in real),
            "simulated_return":any(e["simulated"] and e["outcome"] in ("returned","acknowledged") for e in eligible),
            "pipe":any(e["transport"]=="pipe" for e in real),
            "simulated":any(e["simulated"] for e in eligible),
            "refused":any(e["outcome"]=="refused" for e in eligible),
            "negative":any(e["outcome"] in ("failed","negative_reply") for e in eligible),
            "preview":any(e["outcome"]=="preview" for e in eligible)}


def totals_for(rows):
    totals = {key:sum(bool(v[key]) for v in rows.values()) for key in
              ("registered","engine","windows","route","desktop_only","returned","checked","pipe","simulated","simulated_return","paired","reviewed","refused","negative","preview")}
    totals.update(discovered=len(rows),discoverable=sum(bool(v["visibility"].get("paired")) for v in rows.values()))
    return totals


def validate_receipt(coverage, suite, commit, run, platform):
    """Reconcile a parsed Windows measurement against its already verified platform suite."""
    require(coverage["schema"] == 1 and coverage["version"] == __version__
            and coverage["status"] == suite["status"] == "passed" and not coverage["gaps"]
            and coverage["source_unchanged"] is suite["source_unchanged"] is suite["records_complete"] is True,
            "Incomplete control coverage")
    require(coverage["commit"] == suite["source"]["git_head"] == commit
            and coverage["source_sha256"] == suite["source"]["bundle_sha256"]
            and coverage["platform"] == suite["measured_architecture"]["process_platform"] == platform
            and platform in {"win-x64", "win-arm64"} and coverage["run"] == int(run) > 0
            and coverage["suite"] == suite["suite"] == "complete_engine_discovery"
            and coverage["suite_sha256"] == digest(suite), "Incorrect control measurement provenance")
    operations = coverage["operations"]
    engine, windows, buttons = inventory()
    require(coverage["button_handlers"] == buttons and set(operations) == set(engine) == set(OPERATIONS)
            and windows.keys() <= engine.keys()
            and coverage["catalog_sha256"] == digest({k:op.describe() for k,op in OPERATIONS.items()}),
            "Changed control installation inventory")
    statuses = {test["id"]:test["status"] for test in suite["tests"]}
    require(len(statuses) == len(suite["tests"]) == suite["tests_run"], "Incomplete test population")
    passed = {k for k,v in statuses.items() if v == "passed"}
    seen = set()
    for name, op in OPERATIONS.items():
        row = operations[name]
        local = op.effect == "local"
        paired_only = getattr(op, "paired_only", False)
        expected = {"limited":not(local or op.private or paired_only), "full":not(local or paired_only),
                    "paired":not local, "revoked":False}
        require(row["visibility"] == expected and row["registered"] is True and row["route"] is not local
                and row["desktop_only"] is local and row["restriction"] == (LOCAL[name] if local else None)
                and row["engine"] == engine[name] and row["windows"] == windows.get(name, []),
                "Incorrect operation evidence: " + name)
        for event in row["calls"]:
            seen.add(event["test"])
            require(set(event) == {"test","tool","paired","simulated","invoked","review","postcondition","transport","outcome"}
                    and event["test"] in statuses and event["tool"] in ("query", "execute")
                    and event["transport"] in ("direct","pipe","loopback")
                    and all(type(event[k]) is bool for k in ("paired","simulated","invoked","postcondition"))
                    and (event["review"] is None or type(event["review"]) is bool)
                    and event["outcome"] in ("returned","acknowledged","preview","negative_reply","refused","failed")
                    and (not event["postcondition"] or event["outcome"] in ("returned","acknowledged"))
                    and (not event["invoked"] or (not local and event["review"] is not None
                                                 and (not paired_only or event["paired"]))),
                    "Unbound or invalid control evidence: " + name)
        require(all(row[k] is v for k,v in summarize(row["calls"], passed).items()),
                "Unsubstantiated control claim: " + name)
    summary = totals_for(operations)
    require(coverage["tests"] == {k:statuses[k] for k in seen} and summary == coverage["summary"]
            and summary["checked"] and summary["pipe"], "Incomplete control result attribution")
    return summary


def export(trace,receipt,path):
    require(trace.catalog == dict(OPERATIONS), "Catalog mutated by test suite")
    engine,windows,buttons = inventory()
    visible = probe(trace.catalog)
    statuses = {test["id"]:test["status"] for test in receipt["tests"]}
    passed = {k for k,v in statuses.items() if v=="passed"}
    rows = {}
    for name in sorted(set(engine)|set(windows)|set(trace.catalog)):
        op = trace.catalog.get(name)
        events = trace.events.get(name,[])
        checks = summarize(events,passed)
        require(not events or all(e["test"] in statuses for e in events), "Unbound test event")
        desktop = op is not None and op.effect == "local"
        reason = LOCAL.get(name) if desktop else None
        rows[name] = dict(engine=engine.get(name,[]),windows=windows.get(name,[]),registered=op is not None,
                          visibility=visible.get(name,{}),desktop_only=desktop,restriction=reason,
                          route=bool(name in engine and visible.get(name,{}).get("paired")),
                          calls=events,**checks)
    missing = [k for k,v in rows.items() if not v["registered"] or not v["engine"]
               or (v["desktop_only"] and not v["restriction"])]
    totals = totals_for(rows)
    source=receipt["source"]
    evidence={"schema":1,"version":__version__,"commit":source["git_head"],"source_sha256":source["bundle_sha256"],
              "run":int(os.environ.get("GITHUB_RUN_ID","0")),"platform":architecture_info()["process_platform"],
              "suite":receipt["suite"],"suite_sha256":digest(receipt),"source_unchanged":receipt["source_unchanged"],
              "catalog_sha256":digest({k:op.describe() for k,op in trace.catalog.items()}),
              "status":"passed" if receipt["status"]=="passed" and not missing else "failed",
              "summary":totals,"gaps":missing,"operations":rows,"button_handlers":buttons,
              "tests":{k:statuses[k] for k in sorted({e["test"] for row in rows.values() for e in row["calls"]})},
              "limits":["Discovery checks use synthetic local grants. A route is a declared dispatcher with permission, not a successful execution.",
                        "Returned includes acknowledgements. Checked requires an explicit postcondition in a passing test.",
                        "Local decisions and user homes are test fixtures. Pipe traffic does not establish a ChatGPT Desktop session.",
                        "Simulation detection covers declared test doubles, patched dispatchers and test-local mocks. It cannot certify arbitrary helper code.",
                        "The inventory covers literal Python dispatcher actions and Windows RPC calls. UI handlers and dynamic calls require separate review."]}
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(evidence,indent=2,sort_keys=True,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"control_coverage":totals,"gaps":missing}))
    return evidence["status"]=="passed"


def main():
    from scripts.run_engine_checks import RecordedResult
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--direct-only", action="store_true", help="Local development replay without pipe tests")
    args=parser.parse_args()
    before=capture()
    loader=unittest.TestLoader()
    tests=ROOT/"engine/tests"
    patterns = (["test_full_control.py","test_control_workflows.py","test_control_authorization.py",
                 "test_control_catalog.py","test_measure_control_coverage.py","test_control_reads.py"] if args.direct_only else
                ["test_*control*.py","test_desktop_plugin.py","test_personal_marketplace.py","test_assistant_connection.py"])
    patterns += ["test_session_files.py", "test_plugin_lifecycle.py", "test_paired_*.py", "test_chat_bridge.py"]
    suite=unittest.TestSuite(loader.discover(str(tests),pattern=p) for p in patterns)
    with Measurement() as trace:
        result=unittest.TextTestRunner(resultclass=trace.result_class(RecordedResult)).run(suite)
    stable=capture()==before
    receipt={"status":"passed" if stable and result.wasSuccessful() and result.testsRun>0 else "failed",
             "suite":"direct_control_replay" if args.direct_only else "focused_control_replay",
             "source":before,"source_unchanged":stable,"tests":result.records}
    return 0 if export(trace,receipt,args.output) else 1


if __name__ == "__main__":
    raise SystemExit(main())
