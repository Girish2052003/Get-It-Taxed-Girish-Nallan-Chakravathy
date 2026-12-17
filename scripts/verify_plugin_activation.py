"""Probe the active installed engine before, during and after a launcher transition."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess


def observe_binding(app, home, stage, *, expected_version):
    """Call the installed application under an isolated profile, never a developer's home."""
    if stage not in {"prepare", "activated", "rolled_back", "recovered"}:
        raise ValueError("Invalid activation test stage.")
    from verify_assistant_package import isolated_environment
    if stage == "prepare":
        home.mkdir(parents=True, exist_ok=False)
    if not home.is_dir() or home.resolve(strict=True) != home:
        raise ValueError("Require a private local test profile.")
    engine = app / "engine"
    python = engine / "python.exe"
    code = r'''
import hashlib, json, os, sys
from pathlib import Path
import getittaxed
from getittaxed.__main__ import default_data_dir
from getittaxed.service import Application
from getittaxed.control_pipe import request
from getittaxed.control_catalog import OPERATIONS
home, stage = Path(sys.argv[1]), sys.argv[2]
assert home.samefile(Path.home()) and Path(getittaxed.__file__).resolve().is_relative_to(Path(sys.executable).parent)
assert Path(default_data_dir()).resolve().is_relative_to(home)
app = Application(default_data_dir())
try:
    app.start_desktop_assistant()
    if stage == "prepare":
        assert not app.dispatch("assistant.status", {})["connected"]
        app.dispatch("assistant.pair", dict(full_control=True, share_results=True, confirmed=True,
                      template_path="", source_path="", output_dir="", first_row_headings=False))
    status = app.dispatch("assistant.status", {})
    assert status["marketplace"] and status["autonomous"]
    raw = (app.data_dir / "assistant/selection.json").read_bytes()
    grant = json.loads(raw)
    config = json.loads(Path(status["config_path"]).read_bytes())["mcpServers"]["get-it-taxed"]
    assert config["args"][-1] == grant["id"] and Path(config["command"]).samefile(sys.executable)
    live = request(grant, "info", {})
    assert live["version"] == getittaxed.__version__ and live["autonomous"]
    assert live["operation_count"] == sum(op.effect != "local" for op in OPERATIONS.values())
    if stage == "prepare":
        request(grant, "execute", {"operation":"appearance", "parameters":{"values":{"font_size":19, "theme":"dark"}}})
    view = request(grant, "query", {"operation":"appearance"})["effective"]
    assert view["font_size"] == 19 and view["theme"] == "dark"
    if stage == "recovered":
        app.dispatch("assistant.disconnect", {"confirmed":True})
        assert not app.dispatch("assistant.status", {})["connected"]
    print(json.dumps({"version":live["version"], "operations":live["operation_count"],
                      "binding":hashlib.sha256(raw).hexdigest()}))
finally:
    app.shutdown()
'''
    run = subprocess.run([str(python), "-B", "-E", "-X", "utf8", "-c", code, str(home), stage],
                         env=isolated_environment(home), cwd=engine, capture_output=True, timeout=100)
    if run.returncode:
        # Keep identifiers, profiles and generated commands out of build output.
        details = run.stderr.decode("utf-8", "replace")
        location = [line.strip() for line in details.splitlines() if 'File "<string>", line ' in line]
        raise ValueError(f"Installed plugin failed at {stage} {location[-1:]}")
    result = json.loads(run.stdout.splitlines()[-1])
    if result["version"] != expected_version or result["operations"] <= 0:
        raise ValueError("The live binding reports the wrong application.")
    # Compare in memory only. Do not retain any connection hashes in the receipt.
    return result
