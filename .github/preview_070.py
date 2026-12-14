"""Publish only the tested, isolated 0.7.0 preview. No stable feed or release edits."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

REPO = "Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy"
RUN = 49292483122
SOURCE = "bf61d277d1bc382bf703a1d18de473e175866c04"
TAG = "v0.7.0-preview.1"
NOTES = Path("docs/PREVIEW-0.7.0.md")
WINDOWS = "GetItTaxed-0.7.0-Setup.exe"
DEB = "GetItTaxed-0.7.0-Linux-Universal.deb"
TAR = "GetItTaxed-0.7.0-Linux-Universal.tar.gz"
REPORT = "installed-assessment.json"
PINS = {
    "Installed-assessment": (16761445341, "9241398fe413e0e23f1861931ebf2550ac40fac21f8272b724fc63bd53065ad5",
                             {REPORT}),
    "GetItTaxed-Universal": (16757819499, "4e1b87f9f4ade52c34336a5e9da6a7c2b56824e0efb74bac6e643a69b98b9433",
                             {WINDOWS, "universal-build.json"}),
    "GetItTaxed-Universal-linux": (16755236795, "5a888fc6566b3ab95010b95b905f8fbf467ca94be7d18336bd3300bd4da03e79",
                                   {DEB, TAR, "universal-posix-build-linux.json"}),
}
CASES = {
    WINDOWS: ("arm64-compatible-x64", "arm64-native", "x64-compatible-x86", "x64-native"),
    DEB: ("linux-arm64-deb", "linux-x64-deb"),
    TAR: ("linux-arm64-tar", "linux-x64-tar"),
}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True, timeout=600).strip()


def api(path, *args):
    return json.loads(gh("api", f"repos/{REPO}/{path}", *args))


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_main_and_stable():
    heads = api("branches?per_page=2")
    require([(r["name"], r["commit"]["sha"]) for r in heads] == [("main", os.environ["GITHUB_SHA"])],
            "Main moved or another branch is present")
    latest = api("releases/latest")
    require(latest["id"] == 479022169 and latest["tag_name"] == "v0.6.0"
            and not latest["draft"] and not latest["prerelease"], "Stable release changed")


def preview_ids():
    ids = gh("api", f"repos/{REPO}/releases?per_page=10", "--paginate", "--jq",
             f'.[] | select(.tag_name == "{TAG}") | .id')
    return [int(value) for value in ids.splitlines()]


def prepare(folder):
    run = api(f"actions/runs/{RUN}")
    require(run["id"] == RUN and run["head_sha"] == SOURCE and run["event"] == "push"
            and run["path"] == ".github/workflows/build.yml" and run["run_attempt"] == 1
            and run["conclusion"] == "success" and run["repository"]["full_name"] == REPO,
            "Unexpected native build")
    result, tested, observed = {}, {}, {}
    for name, (identifier, pin, members) in PINS.items():
        endpoint = f"actions/artifacts/{identifier}"
        record = api(endpoint)
        require(record["id"] == identifier and record["name"] == name and not record["expired"]
                and record["workflow_run"]["id"] == RUN and record["workflow_run"]["head_sha"] == SOURCE
                and record["digest"] == "sha256:" + pin, "Unexpected artifact " + name)
        archive = folder / "download.zip"
        with archive.open("wb") as stream:
            subprocess.run(["gh", "api", f"repos/{REPO}/{endpoint}/zip"],
                           stdout=stream, timeout=480, check=True)
        require(archive.stat().st_size == record["size_in_bytes"] and sha(archive) == pin, "Damaged " + name)
        with zipfile.ZipFile(archive) as z:
            require(len(z.namelist()) == len(members) and set(z.namelist()) == members,
                    "Unexpected ZIP members")
            if REPORT in members:
                report = json.loads(z.read(REPORT))
                require(report["commit"] == SOURCE and report["run"] == RUN and report["version"] == "0.7.0"
                        and report["publication_allowed"] is False, "Unexpected candidate assessment")
                tested = report["installers"]
            for original in sorted(members & CASES.keys()):
                path = folder / original.replace("0.7.0", TAG[1:])
                with z.open(original) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                digest = sha(path)
                result[path.name] = (path.stat().st_size, "sha256:" + digest)
                observed.update(dict.fromkeys(CASES[original], digest))
    require(len(observed) == 8 and observed == tested, "Installer bytes differ from tested cases")
    sums = folder / "SHA256SUMS.txt"
    sums.write_text("".join(f"{digest[7:]}  {name}\n" for name, (_, digest) in sorted(result.items())),
                    encoding="ascii")
    result[sums.name] = (sums.stat().st_size, "sha256:" + sha(sums))
    return result


def verify(release, identifier, expected, draft):
    require(release["id"] == identifier and release["draft"] is draft and release["prerelease"] is True
            and release["tag_name"] == TAG and release["target_commitish"] == SOURCE
            and release["body"].strip() == NOTES.read_text(encoding="utf-8").strip(), "Wrong preview identity")
    assets = release["assets"]
    require(len(assets) == len(expected) == 4 and all(a["state"] == "uploaded" for a in assets)
            and {a["name"]: (a["size"], a["digest"]) for a in assets} == expected,
            "Release assets missing or changed")


def main():
    require(os.environ.get("GH_TOKEN") and os.environ.get("GITHUB_REPOSITORY") == REPO
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("GITHUB_EVENT_NAME") in {"push", "workflow_dispatch"}, "Unexpected caller")
    require("preview" in NOTES.read_text(encoding="utf-8").lower(), "Missing preview notice")
    check_main_and_stable()
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        expected = prepare(folder)
        check_main_and_stable()
        require(not preview_ids() and not api("git/matching-refs/tags/" + TAG), "Preview already exists")
        url = gh("release", "create", TAG, "--repo", REPO, "--draft", "--prerelease", "--latest=false",
                 "--title", "Get It Taxed 0.7.0 Preview 1 (isolated testing only)", "--target", SOURCE,
                 "--notes-file", str(NOTES), *(str(folder / n) for n in sorted(expected)))
        identifier, = preview_ids()
        draft = api(f"releases/{identifier}")
        require(draft["html_url"] == url, "Draft identity mismatch")
        verify(draft, identifier, expected, True)
        check_main_and_stable()
        require(not api("git/matching-refs/tags/" + TAG), "Tag appeared while uploading")
        # Only promote this exact new draft. Never edit a release found by tag.
        api(f"releases/{identifier}", "--method", "PATCH", "-F", "draft=false", "-F", "prerelease=true",
            "-f", "make_latest=false")
        live = api("releases/tags/" + TAG)
        verify(live, identifier, expected, False)
        target = api("git/ref/tags/" + TAG)["object"]
        require(target["type"] == "commit" and target["sha"] == SOURCE, "Wrong preview tag")
        check_main_and_stable()
        print(live["html_url"], json.dumps(expected, sort_keys=True))


if __name__ == "__main__":
    main()
