"""Public issue tables and byte-exact recognition of earlier delivery tables."""
from __future__ import annotations

import csv
from pathlib import PureWindowsPath


_FIELDS = ("category", "sheet", "cell", "task_id", "reason")
_CONTEXT = ("scope", "company", "branch", "report_number", "report_file")


def issue_rows(manifest):
    """Preserve occurrence order. Never infer ownership by matching task IDs."""
    issues = manifest["issues"]
    start = manifest["branch_issue_start"]
    if type(start) is not int or not 0 <= start <= len(issues):
        raise ValueError("Invalid branch issue offset")

    def row(issue, scope="run", company="", branch="", number="", filename=""):
        return tuple(issue.get(k) for k in _FIELDS) + (scope, company, branch, number, filename)

    for index in range(start):
        yield row(issues[index])
    cursor = start
    for number, result in enumerate(manifest["branches"], 1):
        if result["index"] != number - 1:
            raise ValueError("Branch index differs from report order")
        scope = result["scope"]
        filename = PureWindowsPath(result["report"]).name if result["report"] else ""
        for issue in result["issues"]:
            if cursor >= len(issues) or issues[cursor] != issue:
                raise ValueError("Branch issues differ from the run record")
            yield row(issue, "branch", scope.get("company"), scope.get("branch"), number, filename)
            cursor += 1
    for index in range(cursor, len(issues)):
        yield row(issues[index])


def _plain(value):
    text = "" if value is None else str(value)
    # Quoting alone does not keep a spreadsheet from treating text as a formula.
    if text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def write_issues(stream, manifest):
    writer = csv.writer(stream)
    if "branch_issue_start" not in manifest:
        # Legacy manifests describe exactly the earlier five-column CSV bytes.
        writer.writerow(_FIELDS)
        for issue in manifest["issues"]:
            cells = (issue.get(key) for key in _FIELDS)
            writer.writerow("'" + str(v) if str(v).startswith(("=", "+", "-", "@")) else v for v in cells)
        return
    writer.writerow(_FIELDS + _CONTEXT)
    for row in issue_rows(manifest):
        writer.writerow(map(_plain, row))
