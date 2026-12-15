import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(os.geteuid()==0 and shutil.which('rsync'),'Updater harness requires root and rsync')
class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'source';self.app=self.root/'runtime';self.data=self.root/'data';self.bin=self.root/'bin'
        for base in [self.source,self.app]:
            for folder in ['pi_player','static','deploy']:(base/folder).mkdir(parents=True)
            (base/'requirements.txt').write_text('fixture==1\n')
        (self.source/'pi_player/__init__.py').write_text('__version__="new"\n')
        (self.app/'pi_player/__init__.py').write_text('__version__="old"\n')
        (self.app/'static/old.js').write_text('old')
        (self.source/'static/new.js').write_text('new')
        (self.source/'deploy/update.sh').write_bytes((ROOT/'deploy/update.sh').read_bytes())
        (self.source/'pi_player/build_identity.py').write_bytes((ROOT/'pi_player/build_identity.py').read_bytes())
        (self.source/'deploy/video-dependencies.sh').write_text('printf "video-dependencies %s\\n" "$*" >> "$TEST_LOG"\n')
        (self.app/'.venv/bin').mkdir(parents=True)
        self.data.mkdir();(self.data/'database').write_text('original data')
        self.bin.mkdir()
        self.env={**os.environ,'PATH':str(self.bin)+os.pathsep+os.environ['PATH'],
                  'PI_PLAYER_APP_DIR':str(self.app),'PI_PLAYER_DATA_DIR':str(self.data),
                  'PI_PLAYER_BACKUP_ROOT':str(self.root/'backups'),'TEST_LOG':str(self.root/'calls')}
        def executable(path,code):path.write_text(code);path.chmod(0o755)
        executable(self.app/'.venv/bin/python',f'''#!{sys.executable}
import os,sys
if sys.argv[1:3]==['-m','pip']:
    with open(os.environ['TEST_LOG'],'a') as f:f.write(sys.argv[3]+'\\n')
    if sys.argv[3]=='install' and os.environ.get('FAIL_INSTALL'):sys.exit(1)
    sys.exit(0)
os.execv({sys.executable!r},[{sys.executable!r}]+sys.argv[1:])
''')
        executable(self.bin/'systemctl',f'''#!{sys.executable}
import os,sys
with open(os.environ['TEST_LOG'],'a') as f:f.write('systemctl '+' '.join(sys.argv[1:])+'\\n')
from pathlib import Path
marker=Path(os.environ['TEST_LOG']+'.kiosk-failed')
if sys.argv[1:]==['is-active','--quiet','getty@tty1.service']:
    sys.exit(1 if marker.exists() or os.environ.get('HEADLESS') else 0)
if sys.argv[1:]==['restart','getty@tty1.service']:
    if os.environ.get('FAIL_KIOSK_ALWAYS') or (os.environ.get('FAIL_KIOSK_ONCE') and not marker.exists()):
        marker.touch()
        sys.exit(1)
    marker.unlink(missing_ok=True)
sys.exit(0)
''')
        executable(self.bin/'curl',f'''#!{sys.executable}
import json,os,re,runpy
from pathlib import Path
version=re.search(r'__version__\\s*=\\s*["\\\']([^"\\\']+)',(Path(os.environ['PI_PLAYER_APP_DIR'])/'pi_player/__init__.py').read_text()).group(1)
root=Path(os.environ['PI_PLAYER_APP_DIR'])
result={{'ok':True,'version':version}}
if (root/'pi_player/build_identity.py').exists():
    result['build_id']=runpy.run_path(str(root/'pi_player/build_identity.py'))['runtime_identity'](root)
    if os.environ.get('FAIL_BUILD_ID'):result['build_id']='wrong'
print(json.dumps(result))
''')
        executable(self.bin/'sleep','#!/bin/sh\nexit 0\n')
    def run_update(self,*args,fail=False,extra=None):
        env={**self.env,'PI_PLAYER_MPV_DEPS':'0',**(extra or {})}
        if fail:env['FAIL_INSTALL']='1'
        return subprocess.run(['bash',str(self.source/'deploy/update.sh'),*args],env=env,text=True,capture_output=True)
    def test_success_and_manual_rollback(self):
        result=self.run_update();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('Update complete: new',result.stdout)
        self.assertIn('Verified application fingerprint:',result.stdout)
        self.assertTrue((self.app/'static/new.js').exists())
        self.assertFalse((self.app/'static/old.js').exists())
        calls=(self.root/'calls').read_text();self.assertLess(calls.index('video-dependencies'),calls.index('download'));self.assertLess(calls.index('download'),calls.index('systemctl stop'))
        snapshot=next(p for p in (self.root/'backups').iterdir() if (p/'complete').exists())
        self.assertTrue((snapshot/'artifact-id').is_file())
        self.assertTrue((snapshot/'activation-state').is_file())
        (self.data/'database').write_text('post-update change')
        result=self.run_update('--rollback',str(snapshot));self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('"old"',(self.app/'pi_player/__init__.py').read_text())
        self.assertEqual((self.data/'database').read_text(),'original data')
        self.assertTrue((self.app/'static/old.js').exists())
    def test_os_dependency_failure_does_not_stop_runtime(self):
        (self.source/'deploy/video-dependencies.sh').write_text('exit 7\n')
        result=self.run_update();self.assertNotEqual(result.returncode,0)
        self.assertIn('"old"',(self.app/'pi_player/__init__.py').read_text())
        self.assertEqual((self.data/'database').read_text(),'original data')
        self.assertNotIn('systemctl stop',(self.root/'calls').read_text())

    def test_dependency_failure_restores_snapshot(self):
        result=self.run_update(fail=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('restoring application and data snapshot',result.stderr)
        self.assertIn('"old"',(self.app/'pi_player/__init__.py').read_text())
        self.assertTrue((self.app/'static/old.js').exists())
        self.assertFalse((self.app/'static/new.js').exists())
        self.assertEqual((self.data/'database').read_text(),'original data')
        self.assertIn('systemctl start pi-player-api.service',(self.root/'calls').read_text())
    def test_failure_after_api_restart_restores_health_and_recycles_kiosk(self):
        result=self.run_update(extra={'FAIL_KIOSK_ONCE':'1'})
        self.assertNotEqual(result.returncode,0)
        self.assertIn('Automatic rollback: restored runtime health',result.stderr)
        self.assertTrue((self.app/'static/old.js').exists())
        calls=(self.root/'calls').read_text()
        self.assertEqual(calls.count('systemctl restart getty@tty1.service'),2)
        self.assertEqual(calls.count('systemctl start pi-player-api.service'),2)

    def test_same_version_wrong_loaded_artifact_is_rejected(self):
        (self.source/'pi_player/__init__.py').write_text('__version__="old"\n')
        result=self.run_update(extra={'FAIL_BUILD_ID':'1'})
        self.assertNotEqual(result.returncode,0)
        self.assertIn('Automatic rollback: restored runtime health',result.stderr)
        self.assertTrue((self.app/'static/old.js').exists())


    def test_failed_kiosk_recovery_keeps_timers_stopped(self):
        result=self.run_update(extra={'FAIL_KIOSK_ALWAYS':'1'})
        self.assertEqual(result.returncode,2,result.stdout+result.stderr)
        self.assertIn('Restored API healthy but kiosk/timer recovery failed',result.stderr)
        calls=(self.root/'calls').read_text()
        self.assertEqual(calls.count('systemctl restart getty@tty1.service'),2)
        self.assertNotIn('systemctl start pi-player-watchdog.timer',calls)
        self.assertNotIn('systemctl start pi-player-health.timer',calls)
        self.assertTrue((self.app/'static/old.js').exists())

    def test_headless_update_does_not_start_kiosk(self):
        result=self.run_update(extra={'HEADLESS':'1'})
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn('systemctl restart getty@tty1.service',(self.root/'calls').read_text())

    def test_equal_timestamp_bytecode_removed_on_update_and_restore(self):
        def write_probe(root,value):
            probe=root/'pi_player/probe.py'
            probe.write_text(f'VALUE={value!r}\n')
            os.utime(probe,(1700000000,1700000000))
            return probe
        old=write_probe(self.app,'old')
        write_probe(self.source,'new')
        py_compile.compile(str(old),doraise=True)
        def loaded():
            return subprocess.check_output([sys.executable,'-c',
                'import sys;sys.path.insert(0,sys.argv[1]);from pi_player.probe import VALUE;print(VALUE)',
                str(self.app)],text=True).strip()
        self.assertEqual(loaded(),'old')
        result=self.run_update()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(loaded(),'new')
        snapshot=next(p for p in (self.root/'backups').iterdir() if (p/'complete').exists())
        # The snapshot's source is old but its cached code says new.
        cached=write_probe(snapshot/'application','new')
        py_compile.compile(str(cached),doraise=True)
        write_probe(snapshot/'application','old')
        result=self.run_update('--rollback',str(snapshot))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(loaded(),'old')


    def test_runtime_sealed_and_data_ownership_preserved(self):
        original=(self.data/'database').stat().st_uid
        # Existing installations used appliance-writable executable files.
        app_file=self.app/'pi_player/__init__.py'
        app_file.chmod(0o666)
        result=self.run_update()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(app_file.stat().st_uid,0)
        self.assertEqual(app_file.stat().st_mode & 0o022,0)
        self.assertEqual((self.data/'database').stat().st_uid,original)
        snapshot=next(p for p in (self.root/'backups').iterdir() if (p/'complete').exists())
        result=self.run_update('--rollback',str(snapshot))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(app_file.stat().st_uid,0)
        self.assertEqual(app_file.stat().st_mode & 0o022,0)


    def test_optional_package_provisioning_is_explicit(self):
        # Only the isolated dependency stub is invoked; no package manager.
        deps=self.source/'deploy/video-dependencies.sh'
        deps.write_text('echo "video-dependencies $*" >> "$TEST_LOG"\n'
                        'if [[ "$*" == *--mpv* ]]; then exit 7; fi\n')
        # Substitute the token path in the copied updater only, never /etc.
        updater=self.source/'deploy/update.sh'
        token=self.root/'opt-in'
        updater.write_text(updater.read_text().replace('/etc/pi-player/mpv-token',str(token)))
        for kind in ('absent','invalid','dangling'):
            with self.subTest(kind=kind):
                token.unlink(missing_ok=True)
                if kind=='invalid': token.write_text('invalid')
                if kind=='dangling': token.symlink_to(self.root/'missing')
                result=self.run_update()
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=(self.root/'calls')
        self.assertNotIn('video-dependencies --mpv',calls.read_text())
        calls.write_text('')
        result=self.run_update(extra={'PI_PLAYER_MPV_DEPS':'1'})
        self.assertNotEqual(result.returncode,0)
        self.assertIn('video-dependencies --mpv',calls.read_text())
        self.assertNotIn('systemctl stop',calls.read_text())
