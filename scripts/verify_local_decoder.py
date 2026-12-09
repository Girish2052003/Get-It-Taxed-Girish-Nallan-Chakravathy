"""Reproduce actual llama.cpp b12977 coordinate/citation decoder checks.

Developer diagnostic for the measured Linux shared-library build; no model,
inference endpoint, private workbook, tokenizer or network request is used.

Example, after obtaining the official b12977 runtime and matching source:
    python scripts/verify_local_decoder.py --runtime /path/to/runtime \
        --headers /path/to/llama.cpp --output /path/to/decoder-receipt.json

--headers accepts a source checkout or the eleven listed headers in one folder.
Header hashes normalize line endings and trailing newlines only. The fixed pins
make the internal C++ ABI explicit; another runtime needs its own reviewed pins.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from getittaxed import __version__
from getittaxed.contracts import address
from getittaxed.planning import READ_SCHEMA
from getittaxed.planning_schemas import CELL_COORDINATE, REFERENCE, inventory_request_schema
from getittaxed.providers import _portable_schema

SOURCE_URL = "https://github.com/ggml-org/llama.cpp/tree/b12977"
BUILD = 12977
COMMIT = "1579b0254"
HEADER_SHA256 = {
    "common/json.h": "a352f31307f1be2bdb34c027b876f42a1c5d1ea775cc8e4f11d703b16c40d22f",
    "common/json-schema.h": "89ad0af2c2ccb023633dd1f68630334e7d263159b887dacc01e73ead0ba3c279",
    "common/json-schema-to-grammar.h": "9e4d9f1d426bef42e1ebcb66c551fe3f2eae700a361e7e698f2e382d600432ca",
    "src/llama-grammar.h": "464cb901893cbee6e0fec1aa35a997c7cd6bdfd72ea680a771a19e18964ae54e",
    "include/llama.h": "c959c06ffe64453f92101420bcd152dae5874a7751232b84679bb637322580a0",
    "ggml/include/ggml.h": "b9d78326a718c78caadb2d64663026853f3995587bbce6faf1a35baf1057cbc1",
    "ggml/include/gguf.h": "108cb431b4e2c04e1ff1f1f21a8588a019da7d1f24ceca610d0d1ff0e24769fa",
    "ggml/include/ggml-cpu.h": "316279e004cdeb8e6ef78599acb602bf79a8abdf897fed9fd1914808c1518c6e",
    "ggml/include/ggml-alloc.h": "d114067f9099c4a0e2bbc0625c676d4894d9cf0ea27168ee072c7de0e71bb51d",
    "ggml/include/ggml-opt.h": "3586de1bc8a934b5c72339e2b6937b0641e8f149b512231e666f67de0736eea2",
    "ggml/include/ggml-backend.h": "31879e16308b7894f2156d34d0fb4fbf62e919c11799ebe656e5f9b2d2415052",
}
COLUMNS = ("A", "Z", "AA", "ZZ", "AAA", "WZZ", "XAA", "XEZ", "XFA", "XFD", "XFE", "XZZ", "YAA", "ZZZ", "AAAA")
ROWS = (0, 1, 9, 10, 999999, 1000000, 1039999, 1040000, 1047999, 1048000, 1048499,
        1048500, 1048569, 1048570, 1048576, 1048577, 9999999)
MALFORMED = ("Count of qualifying entries", "Future schedule!D17", "D17:F19", "$D$17", "d17", "D017",
             " D17", "D17 ", "D17\n", "D17\r", "D17\t", "", "A١", "Ａ1")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare_headers(source, destination):
    for relative, expected in HEADER_SHA256.items():
        path = source / relative
        if not path.is_file():
            path = source / Path(relative).name
        normalized = (path.read_text(encoding="utf-8").rstrip("\n") + "\n").encode("utf-8")
        if hashlib.sha256(normalized).hexdigest() != expected:
            raise ValueError("Official b12977 header hash mismatch: " + relative)
        (destination / path.name).write_bytes(normalized)


def prepare_fixtures(destination):
    coordinates = [column + str(row) for column in COLUMNS for row in ROWS] + list(MALFORMED)
    expected = [bool(address(value) and value.upper() == value) for value in coordinates]
    wire = _portable_schema(inventory_request_schema(READ_SCHEMA))
    cases = [(accepted, coordinate) for coordinate, accepted in zip(coordinates, expected)]
    reference_cases = []
    keys = ("sheet", "cell", "instruction_id", "text", "ref_id", "unexpected")
    for count in range(len(keys) + 1):
        for selected in itertools.combinations(keys, count):
            for malformed in (None, *selected):
                reference = {key: (7 if key == malformed else "r_" + "A" * 22 if key == "ref_id"
                                   else "current-template-reference") for key in selected}
                legacy = ("sheet" in selected and ("cell" in selected) != ("instruction_id" in selected)
                          and "ref_id" not in selected and "unexpected" not in selected)
                accepted = (legacy or set(selected) == {"ref_id"}) and malformed is None
                reference_cases.append((accepted, reference))
    for malformed in ("", "r_", "r_" + "A" * 21, "r_" + "A" * 23, "R_" + "A" * 22,
                      "r_" + "!" * 22, "r_" + "A" * 21 + "z", "r_" + "A" * 22 + "\n",
                      " r_" + "A" * 22, "r_" + "A" * 22 + " ", "r_" + "Ａ" * 22):
        reference_cases.append((False, {"ref_id": malformed}))
    schemas = {"coordinate": CELL_COORDINATE, "full-inventory-wire": wire,
               "reference": _portable_schema(REFERENCE), "full-inventory-references": wire}
    counts = {}
    for name, schema in schemas.items():
        (destination / (name + ".json")).write_text(json.dumps(schema), encoding="utf-8")
        lines = []
        selected_cases = reference_cases if name in ("reference", "full-inventory-references") else cases
        for accepted, item in selected_cases:
            value = item if name in ("coordinate", "reference") else {
                "requirements": [{"sheet": "Future schedule", "target": item if name == "full-inventory-wire" else "D17",
                                  "description": "Compute the requested count", "metric": "count",
                                  "refs": [item if name == "full-inventory-references" else
                                           {"sheet": "Future schedule", "cell": "A2"}]}],
                "scope": {}, "issues": []}
            lines.append(f"{int(accepted)}\t{json.dumps(value)}\n")
        (destination / (name + ".tsv")).write_text("".join(lines), encoding="utf-8")
        valid = sum(accepted for accepted, _ in selected_cases)
        counts[name] = {"cases_passed": len(selected_cases), "valid_accepted": valid,
                        "invalid_rejected": len(selected_cases) - valid}
    return counts


def build_receipt(runtime, work, results, runtime_version, measured_utc):
    # Only public source names, hashes and measurements belong in this receipt.
    return {
        "schema": 1, "product_release": __version__, "measured_utc": measured_utc,
        "status": "passed", "claim": "Coordinate and exclusive citation/reference-ID JSON-schema conversion and actual decoder admission only",
        "runtime": {"name": "llama.cpp", "tag": "b12977", "build": BUILD, "commit": COMMIT,
                    "version_output": runtime_version.strip(), "platform": "Linux x86_64",
                    "binary_sha256": {name: sha256(runtime / name) for name in
                                      ("llama-server", "libllama-common.so.1.1.1", "libllama.so.1.1.1")}},
        "method": {
            "converter": "Installed json_schema_to_grammar; default output equals forced GBNF output",
            "parser": "Installed llama_grammar_parser and llama_grammar_accept with no vocabulary/model",
            "expected_contract": "Uppercase bounded A1 target; citation is either a lone r_ plus 22-character unpadded base64url reference ID (128-bit SHA-256 prefix, final character A/Q/g/w), or required sheet plus exactly one of cell or instruction_id with optional text; all strings and no other fields. Full identity collision rejection, template binding/delivery/grounding are checked separately by the application.",
            "headers_source": SOURCE_URL, "header_hash_normalization": "UTF-8, LF, one terminal newline",
            "header_sha256": HEADER_SHA256,
            "probe_source": "scripts/verify_local_decoder.cpp",
            "probe_source_sha256": sha256(Path(__file__).with_suffix(".cpp")),
            "reproduction_driver": "scripts/verify_local_decoder.py",
            "reproduction_driver_sha256": sha256(__file__),
        },
        "case_scope": {"unique_coordinates": len(COLUMNS) * len(ROWS) + len(MALFORMED),
                       "applied_separately_to": ["coordinate", "full-inventory-wire"],
                       "column_boundaries": list(COLUMNS), "row_boundaries": list(ROWS),
                       "malformed_categories": ["heading prose", "worksheet prefix", "range", "absolute dollar notation",
                           "lowercase", "leading zero", "surrounding whitespace", "newline/carriage return/tab",
                           "empty string", "Arabic numeral", "fullwidth Latin letter"],
                       "reference_cases": next(r["cases_passed"] for r in results if r["schema"] == "reference"),
                       "references_applied_separately_to": ["reference", "full-inventory-references"],
                       "reference_variations": "All subsets of sheet/cell/instruction_id/text/ref_id/unexpected; each present field independently changed to an integer. Covers valid legacy citations and lone reference IDs, mixed ID/location/text, both/neither locators, missing sheet, wrong types, extra keys, and invalid ID length, prefix, alphabet or surrounding whitespace."},
        "results": results,
        "input_sha256": {entry["schema"] + suffix: sha256(work / (entry["schema"] + suffix))
                         for entry in results for suffix in (".json", ".tsv")},
        "grammar_sha256": {entry["schema"]: sha256(work / (entry["schema"] + ".json.gbnf")) for entry in results},
        "limits": {"model_loaded": False, "inference_requests": 0, "network_requests": 0,
                   "financial_acceptance": False, "native_windows_runtime_acceptance": False,
                   "statement": "This checks decoder syntax/bounds. It does not establish model interpretation, evidence completeness or financial correctness."},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--headers", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compiler", default="g++")
    args = parser.parse_args(argv)
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        parser.error("This diagnostic is pinned to the measured Linux x86_64 b12977 shared-library build.")
    runtime = args.runtime.resolve(strict=True)
    environment = dict(os.environ, LD_LIBRARY_PATH=str(runtime))
    environment.pop("LD_PRELOAD", None)
    environment.pop("LD_AUDIT", None)
    version = subprocess.run([str(runtime / "llama-server"), "--version"], text=True, capture_output=True,
                             check=True, timeout=30, env=environment)
    version_text = version.stdout + version.stderr
    match = re.search(r"build (\d+), commit ([0-9a-f]+)", version_text)
    if not match or int(match[1]) != BUILD or not match[2].startswith(COMMIT):
        raise ValueError("Runtime build does not match the pinned official headers.")
    with tempfile.TemporaryDirectory(prefix="getittaxed-decoder-") as temporary:
        work = Path(temporary)
        prepare_headers(args.headers.resolve(strict=True), work)
        expected = prepare_fixtures(work)
        executable = work / "probe"
        subprocess.run([args.compiler, "-std=c++17", "-O2", str(Path(__file__).with_suffix(".cpp")),
                        "-I", str(work), "-L", str(runtime), "-Wl,-rpath," + str(runtime),
                        "-lllama-common", "-lllama", "-o", str(executable)],
                       check=True, timeout=60, env=environment)
        results = []
        for name, counts in expected.items():
            result = subprocess.run([str(executable), str(work / (name + ".json")), str(work / (name + ".tsv"))],
                                    text=True, capture_output=True, check=True, timeout=30, env=environment)
            measured = json.loads(result.stdout)
            if result.stderr.strip() or any(measured.get(key) != value for key, value in counts.items()):
                raise ValueError("Decoder did not complete all expected cases without diagnostics.")
            if (measured.get("default_decoder_matches_gbnf") is not True or
                    measured.get("model_loaded") is not False or measured.get("inference_requests") != 0):
                raise ValueError("Unexpected decoder diagnostic contract.")
            results.append({"schema": name, **measured})
        receipt = build_receipt(runtime, work, results, version_text,
                                datetime.datetime.now(datetime.timezone.utc).isoformat())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "passed", "distinct_coordinates": expected["coordinate"]["cases_passed"],
                      "distinct_references": expected["reference"]["cases_passed"], "inference_requests": 0}))


if __name__ == "__main__":
    main()
