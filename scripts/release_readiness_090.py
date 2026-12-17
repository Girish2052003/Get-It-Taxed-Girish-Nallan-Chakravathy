"""Keep signed upgrade rehearsal separate from 0.9.0 release and feed activation."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


TARGETS = {"win-x64", "win-arm64"}
LIVE = {"install", "personal_marketplace", "approval", "discovery", "personalization", "settings",
        "execution_modes", "verified_excel", "analytics", "forecast", "learning", "alia", "aicl",
        "multi_agent", "diagnosis", "recovery", "restart", "upgrade", "repair", "revoke",
        "reconnect", "emergency_stop"}


def evidence_hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def review(matrix, source, live=None):
    """Count only independently supplied real-client evidence. Never create it in CI."""
    if (matrix["commit"] != source or matrix["version"] != "0.9.0"
            or not re.fullmatch("[0-9a-f]{40}", source)
            or set(matrix["native"]) != TARGETS or set(matrix["control_coverage"]) != TARGETS
            or set(matrix["installers"]) != {"x64-native","arm64-native","arm64-compatible-x64"}):
        raise ValueError("The installed assessment belongs to another build.")
    reasons = []
    summary = Counter(matrix["master_summary"]) + Counter(matrix["amendment_summary"])
    if sum(summary.values()) != 675 or summary["PASS (declared scope)"] != sum(summary.values()):
        reasons.append("Earlier product requirements remain open.")
    if live is not None and (live.get("commit") != source or live.get("run") != matrix["run"]):
        raise ValueError("The independent observations belong to another release run.")
    evidence = live or {}
    if not evidence_hash(evidence.get("verified_financial_reconciliation_sha256")):
        reasons.append("Independent same-period financial acceptance is missing.")
    for target in sorted(TARGETS):
        row = matrix["control_coverage"][target]
        native = matrix.get("native_control", {}).get(target, {})
        extra = set(native.get("additional", []))
        checked = row["checked"] + len(extra)
        if (native.get("pending") or checked != native.get("combined_checked", checked)
                or not extra <= set(native.get("native_checks", []))
                or len(extra) != len(native.get("additional", []))
                or row["discovered"] != row["registered"] or row["registered"] != row["route"] + row["desktop_only"]
                or not 0 < row["route"] == row["discoverable"] == checked):
            reasons.append(target + " has incomplete independent operation coverage.")
        trial = evidence.get("chatgpt_desktop", {}).get(target, {})
        if (trial.get("client") != "ChatGPT Desktop" or trial.get("simulated") is not False
                or not trial.get("client_version") or not evidence_hash(trial.get("evidence_sha256"))
                or any(trial.get("observations", {}).get(step) is not True for step in LIVE)):
            reasons.append(target + " needs a real ChatGPT Desktop trial.")
    return {"commit": source, "run":matrix["run"], "ready":not reasons, "open":reasons}


def assess(directory, approval):
    lines = (directory / "BUILD-RECEIPT.txt").read_text().splitlines()
    source, = [line.removeprefix("Source commit: ") for line in lines if line.startswith("Source commit: ")]
    name = "installed-assessment.json"
    payload = (directory / name).read_bytes()
    if lines.count("Installed assessment SHA256: " + hashlib.sha256(payload).hexdigest()) != 1:
        raise ValueError("The assessment differs from the draft receipt.")
    return review(json.loads(payload), source, json.loads(approval.read_bytes()) if approval.exists() else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--github-output", type=Path, required=True)
    args = parser.parse_args()
    verdict = assess(args.directory, args.observations)
    print(json.dumps(verdict))
    (args.directory / "readiness-090.json").write_text(json.dumps(verdict, indent=2)+"\n")
    with args.github_output.open("a", encoding="utf-8") as out:
        out.write("ready="+str(verdict["ready"]).lower()+"\n")
    if not verdict["ready"]:
        print("::warning::Upgrade rehearsal only. Keep the 0.9.0 draft private and leave all live feeds unchanged.")
