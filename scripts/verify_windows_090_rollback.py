"""Reproduce the original 0.8.3 -> 0.9.0 rollback on an older NT 10 build.

This is a historical negative control. Use the original release hash even
when a later correction carries the same product version. No live user data.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from published_release_history import PUBLISHED_CLIENTS
from verify_installer_architecture import prepare_portable, sha256_file

ORIGINAL = '807cda642a0b1b127fdbf97fa7aec70cf2e873a01250deffaf752fb24a790ff6'


def verify(portable, original, evidence):
    major, _, build = sys.getwindowsversion().platform_version
    if major != 10 or not 10240 <= build < 22621:
        raise RuntimeError('This regression needs an actual Windows build below the original cutoff.')
    prior = PUBLISHED_CLIENTS['0.8.3']['win-x64']['sha256']
    if sha256_file(portable) != prior or sha256_file(original) != ORIGINAL:
        raise ValueError('Historical input identity differs from the original release.')
    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / 'client'
        prepare_portable(portable, root, 'win-x64', '0.8.3')
        launcher = root / 'GetItTaxed.Launcher.exe'
        interpreter = root / 'app/engine/python.exe'
        data = Path(work) / 'synthetic'
        data.mkdir()
        env = dict(os.environ, LOCALAPPDATA=str(data), PYTHONDONTWRITEBYTECODE='1')
        for key in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP'):
            env.pop(key, None)

        def invoke(*args):
            # The previous updater records both the engine PID and its parent.
            script = 'import sys,subprocess;sys.exit(subprocess.run(sys.argv[1:]).returncode)'
            return subprocess.check_output([sys.executable, '-I', '-c', script, str(interpreter),
                                            '-B', *args], env=env, text=True, timeout=300).strip()

        identify = 'import getittaxed;print(getittaxed.__version__)'
        assert invoke('-c', identify) == '0.8.3'
        subprocess.run([launcher, '--smoke-test'], env=env, check=True, timeout=120)
        stage = """import json, sys
from getittaxed.updates import UpdateManager
from getittaxed.config import SettingsStore
print(json.dumps(UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get()).install(sys.argv[2])))"""
        staged = json.loads(invoke('-c', stage, str(data), str(original.resolve())))
        assert staged['version'] == '0.9.0' and Path(staged['activation_executable']).samefile(launcher)
        p = subprocess.run([launcher, '--activate', '--no-launch'], env=env, timeout=300)
        log = (root / 'update-recovery.log').read_text(encoding='utf-8-sig')
        print(log[-1200:])
        assert p.returncode == 1 and 'The new desktop could not initialize' in log
        assert 'rolled back' in log and not (root / 'update-transaction.json').exists()
        assert invoke('-c', identify) == '0.8.3'
        subprocess.run([launcher, '--smoke-test'], env=env, check=True, timeout=120)
        receipt = dict(build=build, original_portable_sha256=prior, original_update_sha256=ORIGINAL,
                       staged=staged['version'], new_desktop_health_check_failed=True,
                       restored='0.8.3', restored_health_check_passed=True, rollback_reproduced=True)
        evidence.write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    verify(*map(Path, sys.argv[1:]))
