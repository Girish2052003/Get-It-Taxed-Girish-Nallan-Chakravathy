"""One-time, exact-release promotion. Never overwrite or delete the original assets."""
from pathlib import Path
import hashlib, json, os, shutil, subprocess, sys, time
sys.path.insert(0,str(Path.cwd()/"scripts"))
from verify_published_upgrade import validate_upgrade_result
from verify_native_distribution import verify_result
from prepare_signed_release import verify_receipt

def read(path):
    return json.loads(Path(path).read_bytes())
def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
def gh(*args):
    return subprocess.check_output(["gh",*args],text=True,timeout=420)
def api(path,*args):
    return json.loads(gh("api", "repos/"+repo+"/"+path,*args))
def assets():
    pages=json.loads(gh("api","--paginate","--slurp","repos/"+repo+"/releases/486407299/assets?per_page=100"))
    items=[x for page in pages for x in page]
    result={x["name"]:x for x in items}
    assert len(result)==len(items) and all(x["state"]=="uploaded" for x in items)
    return result
def rename(asset,name,label):
    response=api("releases/assets/"+str(asset["id"]), "--method","PATCH", "-f","name="+name,"-f","label="+label)
    assert response["name"]==name and response["digest"]==asset["digest"]
def guard():
    assert api("git/ref/heads/main")["object"]["sha"]==os.environ["GITHUB_SHA"]
    r=api("releases/latest")
    assert r["id"]==486407299 and r["tag_name"]=="v0.9.0"
    assert not r["draft"] and not r["prerelease"] and not r.get("immutable")

repo=os.environ["GITHUB_REPOSITORY"]
assert repo=="Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy" and os.environ["GITHUB_ACTOR"]=="Girish2052003"
proof=read("publisher/v0.9.0/compatibility.json")
source=proof["build_sha"]
build=proof["build_run"]
assert source=="cfea9a22471f30c0b855f6107a12383b2e1dbc82" and build==50102647365
tag="v0.9.0"
out=Path("outgoing")
tested=Path("tested")
evidence=Path("evidence")
hashes=proof["sha256"]
base=proof["original_assets"]
guard()
run=api("actions/runs/"+str(build))
assert run["head_sha"]==source and run["conclusion"]=="success" and run["head_branch"]=="main"
assert api("actions/runs/"+str(proof["test_only_run"]))["conclusion"]=="success"
assert read("publisher/v0.9.0/trust-migration.json")["source_commit"]==source
assert read(evidence/"main.json")["passed"]
assert read(tested/"Previous-rollback-evidence/previous-rollback.json")["rollback_reproduced"]
original=assets()
for name,(identity,digest) in base.items():
    assert original[name]["id"]==identity and original[name]["digest"]==digest,name
assert set(original)==set(base)
def copy(path,name=None):
    if not name: name=path.name
    assert path.is_file() and not path.is_symlink() and not (out/name).exists()
    shutil.copyfile(path,out/name)
for name in ("FIRST-START.md","RELEASE-VALIDATION.md"):
    copy(Path("docs")/name)
copy(Path("publisher/v0.9.0/BUILD-RECEIPT.txt"))
copy(Path("publisher/v0.9.0/compatibility.json"),"Windows-0.9.0-provenance.json")
copy(tested/"Previous-rollback-evidence/previous-rollback.json","Windows-0.8.3-rollback-reproduced.json")
universal=tested/"GetItTaxed-Universal"
primary="GetItTaxed-0.9.0-Setup.exe"
for name in (primary,"GetItTaxed-Setup.exe","GetItTaxed-0.9.0-Windows-10-11-Setup.exe"):
    copy(universal/primary,name)
receipt=read(universal/"universal-build.json")
assert receipt["setup_sha256"]==hashes[primary] and receipt["x86_included"] is False
assert {e["archive_sha256"] for e in receipt["payloads"]} == {hashes["GetItTaxed-0.9.0-Windows-"+a+".zip"] for a in ("arm64","x64")}
copy(universal/"universal-build.json")
cases={}
for case in ("x64-nt10-20348","x64-native","arm64-native","arm64-compatible-x64"):
    directory=tested/("Universal-installer-evidence-"+case)
    host=read(directory/"install-host.json")
    assert host["source"]==source and int(host["run"])==build
    if case=="x64-nt10-20348": assert int(host["build"])==20348
    installer_case=read(directory/("universal-"+case+".json"))
    assert installer_case["passed"] and installer_case["platform"]==("win-arm64" if case=="arm64-native" else "win-x64")
    copy(directory/("universal-"+case+".json"))
    cases[case]=host
for arch in ("x64","arm64"):
    n="GetItTaxed-0.9.0-Windows-"+arch
    for suffix in (".zip","-Setup.exe"):
        copy(tested/("GetItTaxed-Windows-"+arch)/(n+suffix))
    inspection="native-package-"+arch+".json"
    copy(evidence/("Signed-"+arch)/inspection)
    inspected=read(out/inspection)
    verify_result(inspected,"win-"+arch,"0.9.0",False)
    package="GetItTaxed-0.9.0"+("-Windows-arm64" if arch=="arm64" else "")+".gitu"
    assert inspected["sha256"]==hashes[package] and inspected["portable_sha256"]==hashes[n+".zip"]
    gui=tested/("Interactive-update-evidence-"+arch)/"tested"/("interactive-"+arch+".json")
    assert read(gui)["desktop_ready"] and 100 in read(gui)["visible_progress"]
    copy(gui)
    trial=evidence/("Signed-successor-"+arch)/("visible-update-"+arch+".json")
    assert read(trial)["passed"] and read(trial)["trial_only"] and 100 in read(trial)["visible_progress"]
    copy(trial,"Windows-upgrade-trial-"+arch+".json")
    logs=tested/("Windows-validation-evidence-"+arch)
    form=read(logs/"installed-demo/desktop-integration.json")["windows_form_bindings"]
    assert form["mandatory_update_display_progress_and_retry"] and form["automatic_restart_waits_for_audit_release"]
    for entry in ("update-validation","native-architecture","installed-native-architecture","portable-integrity","crt-bundle-validation","runtime-preparation","managed-runtime-validation"):
        if (logs/(entry+".json")).is_file(): copy(logs/(entry+".json"),entry+"-"+arch+".json")
older=evidence/"Signed-nt10-x64"
proof20348=older/"upgrade-from-0.8.3-win-x64.json"
validate_upgrade_result(read(proof20348),"win-x64","0.8.3","0.9.0")
assert read(older/"os.json")["build"]==20348 and read(proof20348)["update_sha256"]==hashes["GetItTaxed-0.9.0.gitu"]
copy(proof20348,"Windows-20348-upgrade-from-0.8.3.json")
assert read(out/"previous-upgrade-validation.json")["passed"]
report={"windows_hosts":cases,"source_commit":source,"release_tests":int(os.environ["GITHUB_RUN_ID"]),"evidence":{}}
for file in sorted(out.glob("*.json")):
    if file.name in {"Windows-0.9.0-provenance.json","previous-upgrade-validation.json","native-package-x64.json","native-package-arm64.json","universal-build.json"}:
        continue
    report["evidence"][file.name]=read(file)
    file.unlink()
(out/"Windows-tested-systems.json").write_text(json.dumps(report,indent=2)+"\n")
for name,digest in hashes.items():
    if name.endswith((".gitml",".gitmodel")):
        assert original[name]["digest"]=="sha256:"+digest
    else:
        assert name.startswith("GetItTaxed-") and "0.9.1" not in name
        assert sha(out/name)==digest,name
assert {p.name for p in out.iterdir() if p.suffix in (".exe",".gitu",".zip")}=={n for n in hashes if n.endswith((".exe",".gitu",".zip"))}
(out/"SHA256SUMS.txt").write_text("".join(f"{h}  {n}\n" for n,h in sorted(hashes.items())))
verify_receipt(out,repo,"0.9.0",source)
notes=Path("docs/RELEASE-090.md").read_text().rstrip()
notes+="\n\n## Windows verification\n\n"
notes+=f"Use the [corrected source](https://github.com/{repo}/tree/{source}) for these packages. The original source tag and files marked superseded preserve the first build. "
notes+=f"[Windows tests](https://github.com/{repo}/actions/runs/{build}) and [signed upgrade tests](https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}) cover the 0.8.3 upgrade, recovery and restart. "
notes+="The older x64 test used Windows Server 2022 build 20348. It reproduced the original rollback and passed with the correction. Testing has not covered every Windows 10 desktop edition or device. Windows-tested-systems.json contains the correction tests. The older individual evidence and product-wide assessments describe the original build.\n\n"
notes+=f"**Corrected universal installer SHA-256** `{hashes[primary]}`\n"
Path("notes.md").write_text(notes)
# Stage and confirm all bytes before touching any existing public name.
targets={p.name:"sha256:"+sha(p) for p in out.iterdir()}
prefix="Pending-"+str(os.environ["GITHUB_RUN_ID"])+"-"
staged=Path("pending")
staged.mkdir()
def temporary(name): return prefix+name+".pending"
for name in targets:
    os.link(out/name,staged/temporary(name))
paths=sorted(staged.iterdir())
for i in range(0,len(paths),8):
    gh("release","upload",tag,*[str(p) for p in paths[i:i+8]])
data=assets()
for n,digest in targets.items():
    assert data[temporary(n)]["digest"]==digest,n
guard()
# Keep all originals by ID. Renaming is reversible, even if a network call fails.
changed=[]
def replace(asset,name,label):
    changed.append(asset)
    rename(asset,name,label)
try:
    for name in ["native-online-x64.json","native-online-arm64.json","previous-online-0.8.3-win-arm64.json","online-update-validation.json"]:
        replace(original[name],"Superseded-Win11-"+name+".bak","Original delivery evidence - "+name)
    for name in sorted(targets,key=lambda n:(n.endswith(".gitu"),n)):
        if name in original:
            replace(original[name],"Superseded-Win11-"+name+".bak","Superseded original - "+name)
        replace(data[temporary(name)],name,name)
    after=assets()
    for name,digest in targets.items():
        assert after[name]["digest"]==digest and after[name]["id"]==data[temporary(name)]["id"]
    gh("release","edit",tag,"--notes-file","notes.md","--latest")
except BaseException:
    for before in reversed(changed):
        try: rename(before,before["name"],before.get("label") or before["name"])
        except Exception as exc: print("Inspect retained asset",before["id"],type(exc).__name__)
    raise
print("Verified",len(targets),"corrected assets for",source)
