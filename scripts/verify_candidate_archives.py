"""Re-download hosted test archives, verify the zip bytes and bind their files to all installer runs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(stream):
    with stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_archive(path, record, expected):
    require(path.stat().st_size == record["size_in_bytes"], "Archive size mismatch")
    require("sha256:" + digest(path.open("rb")) == record["digest"], "Archive checksum mismatch")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(names) == len(expected) and set(names) == set(expected), "Unexpected file list")
        require(sum(f.file_size for f in archive.infolist()) < 2_000_000_000, "Unexpected size")
        return {name: {"bytes": archive.getinfo(name).file_size, "sha256": digest(archive.open(name))}
                for name in sorted(names)}


def bind_files(files, installers):
    for name, info in files.items():
        if name.endswith('.json'):
            continue
        required = ({"x64-native", "x64-compatible-x86", "arm64-native", "arm64-compatible-x64"}
                    if name.endswith('.exe') else
                    {"linux-" + cpu + ("-deb" if name.endswith(".deb") else "-tar") for cpu in ("x64", "arm64")})
        matched = {key for key, value in installers.items() if value == info["sha256"]}
        require(required == matched, "Installer bytes do not match every expected installation")
        info["tested_cases"] = sorted(matched)


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    run = int(os.environ["CANDIDATE_RUN"])
    revision = os.environ["CANDIDATE_REVISION"]
    version = os.environ["CANDIDATE_VERSION"]
    prefix = f"repos/{repo}/actions"
    lookup = f"{prefix}/runs/{run}"

    def get(url):
        return json.loads(subprocess.check_output(["gh", "api", url]))

    data = get(lookup)
    require(data["head_sha"] == revision and data["event"] == "push" and
            data["path"] == ".github/workflows/build.yml" and data["run_attempt"] == 1 and
            data["conclusion"] == "success" and data["repository"]["full_name"] == repo, "Unexpected source")
    listing = get(lookup + "/artifacts?per_page=100")
    require(len(listing["artifacts"]) == listing["total_count"], "Truncated listing")
    expected = {"Installed-assessment": ["installed-assessment.json"],
                "GetItTaxed-Universal": [f"GetItTaxed-{version}-Setup.exe", "universal-build.json"],
                "GetItTaxed-Universal-linux": [f"GetItTaxed-{version}-Linux-Universal.deb",
                                              f"GetItTaxed-{version}-Linux-Universal.tar.gz",
                                              "universal-posix-build-linux.json"]}
    results = []
    for name, files in expected.items():
        record, = (a for a in listing["artifacts"] if a["name"] == name)
        require(not record["expired"] and record["workflow_run"]["head_sha"] == revision and
                record["workflow_run"]["id"] == run and
                0 < record["size_in_bytes"] < 1_500_000_000, "Unexpected artifact")
        artifact = int(record["id"])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "download.zip"
            with path.open("wb") as stream:
                subprocess.run(["gh", "api", f"{prefix}/artifacts/{artifact}/zip"],
                               stdout=stream, check=True, timeout=360)
            checked = inspect_archive(path, record, files)
            if name == "Installed-assessment":
                with zipfile.ZipFile(path) as archive:
                    assessment = json.loads(archive.read(files[0]))
                require(assessment["commit"] == revision and assessment["run"] == run and
                        assessment["version"] == version and len(assessment["installers"]) == 8,
                        "Source or selection cases do not match")
                continue
        bind_files(checked, assessment["installers"])
        results.append({"name": name, "id": artifact, "run": run, "head": revision,
                        "bytes": record["size_in_bytes"], "digest": record["digest"],
                        "created": record["created_at"], "expires": record["expires_at"],
                        "url": f"https://github.com/{repo}/actions/runs/{run}/artifacts/{artifact}",
                        "files": checked, "verified_download": True,
                        "verification_run": int(os.environ["GITHUB_RUN_ID"])})
        print(name, record["digest"], checked, flush=True)
    Path("installer-downloads.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
