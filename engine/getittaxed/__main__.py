"""Desktop sidecar and developer/CI entry points."""
import argparse
import json
import multiprocessing
import os
import sys
import time
from pathlib import Path


def default_data_dir():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        configured = os.environ.get("XDG_DATA_HOME", "")
        base = Path(configured) if configured and Path(configured).is_absolute() else Path.home() / ".local" / "share"
    return str(base / "GetItTaxed")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="GetItTaxed")
    parser.add_argument("command", choices=["host", "demo", "run", "inspect", "self-test", "mcp"])
    parser.add_argument("--data-dir", default=default_data_dir())
    parser.add_argument("--template")
    parser.add_argument("--source")
    parser.add_argument("--output")
    parser.add_argument("--plan")
    parser.add_argument("--share-results", action="store_true",
                        help="Allow the MCP client to read generated Excel files from this session.")
    parser.add_argument("--first-row-headings", action="store_true",
                        help="Confirm row 1 contains column names on every ordinary source sheet for MCP.")
    parser.add_argument("--mode", choices=["deterministic", "hybrid", "agentic"], action="append",
                        help="Override the saved default for this run only.")
    args = parser.parse_args(argv)
    if args.mode and (len(args.mode) != 1 or args.command != "run"):
        parser.error("--mode may be supplied once for run.")
    if args.command == "mcp":
        if not all((args.template, args.source, args.output)) or args.plan is not None:
            parser.error("mcp requires --template, --source and --output. Imported plans are unavailable.")
        from .mcp import serve
        return serve(args.template, args.source, args.output, args.data_dir,
                     args.share_results, args.first_row_headings)
    if args.share_results or args.first_row_headings:
        parser.error("--share-results and --first-row-headings apply to mcp only.")
    if args.command == "host":
        from .service import serve
        serve(args.data_dir)
        return 0
    if args.command == "inspect":
        from .workbooks import inspect_template
        print(json.dumps(inspect_template(args.template), default=str))
        return 0
    if args.command == "self-test":
        from .expressions import evaluate, evaluate_independent
        from .config import SettingsStore
        from . import __version__
        import sqlite3, lxml, openpyxl, pypdf, cryptography, httpx
        from .source_store import BACKEND
        with sqlite3.connect(":memory:") as database:
            database.execute("CREATE TABLE exact_text(value TEXT)")
            database.execute("INSERT INTO exact_text VALUES(?)", ("12345678901234567890.01",))
            assert database.execute("SELECT value FROM exact_text").fetchone()[0] == "12345678901234567890.01"
        assert str(evaluate("0.1+0.2", {})) == "0.3"
        assert evaluate("0.1+0.2", {}) == evaluate_independent("0.1+0.2", {})
        from .intelligence.selftest import self_test as learning_self_test
        learning = learning_self_test()
        print(json.dumps({"ok": True, "version": __version__, "source_index_backend": BACKEND,
                          "learning": learning,
                          "checks": ["dependencies", "source row-store text preservation", "exact arithmetic", "independent evaluator", "local ML execution and fitting"]}))
        return 0
    from .service import Application
    app = Application(args.data_dir, lambda message: print(json.dumps(message, default=str), flush=True))
    try:
        if args.command == "demo":
            result = app.dispatch("demo.start", {})
        else:
            if not all((args.template, args.source, args.output)):
                parser.error("run requires --template, --source and --output")
            result = app.start({"template_path": args.template, "source_path": args.source, "output_dir": args.output,
                                "plan_path": args.plan, **({"execution_mode": args.mode[0]} if args.mode else {})})
        while result["run_id"] in app.active:
            time.sleep(0.1)
        record = app.record(result["run_id"])
        print(json.dumps({"result": record}, default=str))
        return 0 if record["status"] == "verified" else 2
    finally:
        app.shutdown()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
