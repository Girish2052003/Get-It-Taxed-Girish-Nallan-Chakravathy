"""Native acceptance from the selected published runtime to the signed current update."""
import argparse
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"engine"))
from getittaxed import __version__
from getittaxed.updates import sha256_file
from published_release_history import PUBLISHED_PORTABLES, require_newer_release


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_portable",type=Path)
    parser.add_argument("update",type=Path)
    parser.add_argument("workspace",type=Path)
    parser.add_argument("evidence",type=Path)
    parser.add_argument("--from-version", choices=sorted(PUBLISHED_PORTABLES), default="0.1.0")
    args=parser.parse_args()
    require_newer_release(__version__, [args.from_version])
    old_hash = PUBLISHED_PORTABLES[args.from_version]
    if os.name != "nt":raise RuntimeError("This gate requires native Windows.")
    if sha256_file(args.old_portable) != old_hash:raise RuntimeError("Old public release bytes changed.")
    root=args.workspace.resolve();root.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(args.old_portable) as package:package.extractall(root)
    python=root/"app/engine/python.exe"
    launcher=root/"GetItTaxed.Launcher.exe"
    data=root/"persisted-user-data"
    checks=[]
    def invoke(*arguments,timeout=240):
        # The real updater records its process and parent as owners to wait for.
        # Both must exit before activation; the long-lived test harness must not
        # be that parent. This trampoline preserves the unmodified old protocol.
        trampoline = "import subprocess,sys;sys.exit(subprocess.run(sys.argv[1:]).returncode)"
        return subprocess.run([sys.executable,"-c",trampoline,str(python),"-B",*map(str,arguments)],
                              capture_output=True,text=True,check=True,timeout=timeout).stdout
    def script(text,*args):return json.loads(invoke("-c",text,*args).strip().splitlines()[-1])
    def version():return script("import json;from getittaxed import __version__;print(json.dumps(__version__))")
    def activate():
        subprocess.run([str(launcher),"--activate","--no-launch"],check=True,timeout=180)
    assert version()==args.from_version
    invoke("-m","getittaxed","demo","--data-dir",data)
    prepare = '''import json,sys
from pathlib import Path
from getittaxed.config import SettingsStore
store=SettingsStore(sys.argv[1]); settings=store.get()
settings['profiles']=[{'id':'retained-local','protocol':'openai_chat','model':'synthetic-upgrade-fixture','base_url':'http://127.0.0.1:19000','api_key':'synthetic-upgrade-token','max_output_tokens':4096,'timeout_seconds':73,'temperature':0.2}]
settings['roles']={role:'retained-local' for role in ('planner','verifier','repair')}
settings['max_workers']=2
store.save(settings)
print(json.dumps({'configured':True}))'''
    script(prepare,data)
    inspect_state = '''import json,sys,sqlite3
from getittaxed.config import SettingsStore
from pathlib import Path
store=SettingsStore(sys.argv[1]); settings=store.get()
with sqlite3.connect(Path(sys.argv[1])/'audit.db') as db:
 rows=db.execute('SELECT run,branch,logical,attempts,state FROM audit_tasks ORDER BY run,branch,logical').fetchall()
fields=('id','protocol','model','base_url','max_output_tokens','timeout_seconds','temperature')
print(json.dumps({'profiles':[{key:p.get(key) for key in fields} for p in settings['profiles']],
 'roles':settings['roles'],'max_workers':settings['max_workers'],'network_mode':settings['network_mode'],
 'allow_remote_ai':settings['allow_remote_ai'],
 'credential_retained':store.credentials.get('retained-local')=='synthetic-upgrade-token','tasks':rows}))'''
    before=script(inspect_state,data)
    assert before['credential_retained'] and before['tasks']
    install = '''import json,sys
from getittaxed.updates import UpdateManager
from getittaxed.config import SettingsStore
print(json.dumps(UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get()).install(sys.argv[2])))'''
    staged=script(install,data,args.update.resolve())
    assert staged['version']==__version__ and version()==args.from_version
    checks.append(f"Published {args.from_version} engine verified the real signed current update before staging")
    activate();assert version()==__version__
    assert script(inspect_state,data)==before
    checks.append("Native activation preserved DPAPI credential, provider configuration, verified tasks and original attempt counts")
    memory_seed = '''import json,sys
from getittaxed.audit_memory import MemoryStore
memory=MemoryStore(sys.argv[1])
created=memory.dispatch('memory.add_mapping',{'company':'Synthetic Upgrade Company','mapping_kind':'field','logical':'Quantity','physical':'Units'})
print(json.dumps(created))'''
    created_memory=script(memory_seed,data)
    assert created_memory['trust'] == 'user_approved'
    memory_fingerprint = '''import json,sys,hashlib
from pathlib import Path
root=Path(sys.argv[1])/'memory'
print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*')) if p.is_file()}))'''
    retained_memory=script(memory_fingerprint,data)
    assert retained_memory
    integration=root/"upgraded-desktop-audit"
    subprocess.run([str(launcher),"--integration-test",str(integration)],check=True,timeout=240)
    subprocess.run([sys.executable,str(Path(__file__).with_name('verify_demo.py')),str(integration)],check=True,timeout=30)
    checks.append("Upgraded WPF desktop and its private engine completed the independent two-branch workbook oracle")
    rollback='''import json,sys
from getittaxed.updates import UpdateManager
from getittaxed.config import SettingsStore
print(json.dumps(UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get()).rollback()))'''
    script(rollback,data);activate();assert version()==args.from_version
    assert script(inspect_state,data)==before
    assert script(memory_fingerprint,data)==retained_memory
    checks.append("Rollback reopened the original published runtime with user state intact")
    script(install,data,args.update.resolve());activate();assert version()==__version__
    assert script(inspect_state,data)==before
    assert script(memory_fingerprint,data)==retained_memory
    memory_read='''import json,sys
from getittaxed.audit_memory import MemoryStore
entry=MemoryStore(sys.argv[1]).get(sys.argv[2])
print(json.dumps({'trust':entry['trust'],'labels':entry['payload']['labels']}))'''
    restored_memory=script(memory_read,data,created_memory['id'])
    assert restored_memory['trust']=='user_approved'
    assert restored_memory['labels']==[{'mapping_kind':'field','logical':'Quantity','physical':'Units','schema_headers':[]}]
    checks.append("The same authenticated update safely activated again after rollback")
    checks.append("Provider-independent approved audit knowledge survived rollback and re-upgrade byte-for-byte")
    args.evidence.parent.mkdir(parents=True,exist_ok=True)
    args.evidence.write_text(json.dumps({'passed':True,'from_version':args.from_version,'to_version':__version__,
        'old_portable_sha256':old_hash,'update_sha256':sha256_file(args.update),'checks':checks},indent=2),encoding='utf-8')
    print(json.dumps({'passed':True,'checks':len(checks),'from_version':args.from_version,'to_version':__version__}))


if __name__=='__main__':main()
