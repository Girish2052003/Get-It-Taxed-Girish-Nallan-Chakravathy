"""Explicit dependency policy for native POSIX builds, including ARM32 preparation.

ARM32 has an upstream private CPython and .NET/Avalonia target. Its optional
legacy DuckDB reader has no matching wheel, and zstandard needs a native build
from a hash-pinned publisher source archive. End users never compile/install it.
"""
from __future__ import annotations

ARM32_ZSTANDARD = {
    "name": "zstandard", "version": "0.26.0", "filename": "zstandard-0.26.0.tar.gz",
    "url": "https://files.pythonhosted.org/packages/a9/ba/74dc874b4da1f85dd007ab39aa8e3d740638c7f23b771241b91dc55fbff9/zstandard-0.26.0.tar.gz",
    "sha256": "f8512a3ab00919f3a0352a02478b342bf33f6e71909a07e68a30a87b16c96471",
    "bytes": 730858, "source": "https://pypi.org/pypi/zstandard/0.26.0/json",
}


def dependency_plan(requirements, platform):
    if not isinstance(requirements, str):
        raise ValueError("Pinned Python requirements are required.")
    result = {"platform": platform, "requirements": requirements,
              "pip_format_arguments": ["--only-binary=:all:"], "excluded": [], "source_builds": []}
    if platform != "linux-arm32":
        return result
    lines = requirements.splitlines()
    if lines.count("duckdb==1.4.3") != 1 or lines.count("zstandard==0.26.0") != 1:
        raise ValueError("The ARM32 dependency policy must be reviewed when its pinned dependencies change.")
    source = ARM32_ZSTANDARD
    result["requirements"] = "\n".join(
        "zstandard @ " + source["url"] + "#sha256=" + source["sha256"] if line == "zstandard==0.26.0" else line
        for line in lines if line != "duckdb==1.4.3") + "\n"
    result["pip_format_arguments"].append("--no-binary=zstandard")
    result["excluded"] = [{"requirement": "duckdb==1.4.3", "capability": "legacy_duckdb_history_reader",
        "reason": "No pinned ARMv7 wheel exists. Current SQLite audit history is supported; legacy DuckDB history requires a compatible existing installation/export."}]
    result["source_builds"] = [{**source, "native_compiler_required": True,
                               "reason": "The pinned publisher release has no ARMv7 wheel."}]
    return result


def dotnet_runtime_identifier(platform):
    return "linux-arm" if platform == "linux-arm32" else platform
