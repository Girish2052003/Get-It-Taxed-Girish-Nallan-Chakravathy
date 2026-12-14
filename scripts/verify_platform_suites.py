"""Preserve every platform's observed outcomes and report the exact union separately."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

from source_identity import ROOT
from verify_v06_requirements import PLATFORMS, demand
from verify_v07_requirements import bind_suite


def checkout_identity(source):
    """Compare actual bytes, permitting only Git checkout LF/CRLF conversion across hosts.

    Retain the raw source hash in each receipt. Reject any release-input file not at HEAD.
    """
    dirty = subprocess.check_output(["git","status","--porcelain","--untracked-files=no","--",
                                     "engine","desktop","scripts","packaging","branding",".github/workflows","docs/specs"],cwd=ROOT)
    demand(not dirty, "Tracked application files changed before or during a platform run")
    canonical = {}
    for key in source["files_sha256"]:
        data=(ROOT/key).read_bytes()
        demand(hashlib.sha256(data).hexdigest()==source["files_sha256"][key], "A measured file changed")
        if b"\0" not in data:
            data=data.replace(b"\r\n",b"\n")
        canonical[key]=hashlib.sha256(data).hexdigest()
    return hashlib.sha256(json.dumps(canonical,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def validate_suite(platform, entry, current, canonical, expected):
    arch = entry["measured_architecture"]
    demand(arch["process_platform"]==platform, "Another process architecture supplied the regression results")
    if platform=="win-x86":
        demand(arch["native_platform"]=="win-x64" and arch["emulated"] is True, "Missing WOW64 observation")
    else:
        demand(arch["native_platform"]==platform and arch["emulated"] is (False if platform.startswith("win-") else None),
               "Native execution was not identified")
    source = entry["source"]
    demand(source["git_head"]==current["git_head"] and set(source["files_sha256"])==set(current["files_sha256"]),
           "Platform receipt commit or release paths differ")
    demand(entry["normalized_checkout_sha256"]==canonical, "Platform source contents differ")
    values = source["files_sha256"]
    raw = hashlib.sha256(json.dumps(values,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    demand(raw==source["bundle_sha256"], "Invalid raw source commitment")
    if platform.startswith("linux-"):
        demand(source == current, "Linux release bytes differ")
    outcome = bind_suite(entry, source, expected)
    demand(entry.get("status")=="passed" and set(outcome.values()) <= {"passed","skipped"}, "Unexpected platform results")
    return outcome


def compare_suites(read, central, current):
    canonical = checkout_identity(current)
    expected = {item["id"] for item in central["tests"]}
    observations = {}
    successes = {key:[] for key in sorted(expected)}
    for platform in sorted(PLATFORMS):
        folder = ("Windows-regression-log-"+platform[4:] if platform.startswith("win-")
                  else "POSIX-regression-log-"+platform)
        entry = read(folder,"platform-tests.json")
        values = validate_suite(platform,entry,current,canonical,expected)
        observations[platform] = {"raw_source_sha256":entry["source"]["bundle_sha256"],
                                  "counts":dict(Counter(values.values())),
                                  "skipped":{v["id"]:v.get("detail","") for v in entry["tests"] if v["status"]=="skipped"}}
        for key,status in values.items():
            if status=="passed":
                successes[key].append(platform)
    missing = [key for key,prs in successes.items() if not prs]
    return {"normalized_checkout_sha256":canonical, "per_platform":observations,
            "discovered":len(expected),"passed_on_one_or_more_targets":len(expected)-len(missing),
            "no_host_pass":missing,"selective_passes":{k:v for k,v in successes.items() if 0<len(v)<len(PLATFORMS)},
            "scope":"A pass on another target never substitutes for a skipped result or an untested external condition."}
