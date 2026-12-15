import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class VideoDependenciesTests(unittest.TestCase):
    def test_chromium_default_does_not_contact_package_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for cmd in ("dpkg-query","apt-get"):
                path=root/cmd
                path.write_text("#!/bin/sh\necho called >> \"$TEST_LOG\"\nexit 7\n")
                path.chmod(0o755)
            # Use the real script with only its root guard replaced in a fixture.
            source=(ROOT/"deploy/video-dependencies.sh").read_text()
            source=source.replace('[[ $(id -u) == 0 ]]','[[ 1 == 1 ]]')
            fixture=root/"deps.sh"; fixture.write_text(source)
            env={**os.environ,"PATH":str(root)+os.pathsep+os.environ["PATH"],"TEST_LOG":str(root/"calls")}
            result=subprocess.run(["bash",str(fixture)],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse((root/"calls").exists())
            result=subprocess.run(["bash",str(fixture),"--mpv"],env=env,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertTrue((root/"calls").exists())
