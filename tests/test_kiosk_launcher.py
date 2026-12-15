import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class KioskLauncherTests(unittest.TestCase):
    def test_same_chromium_args_for_bootstrap_and_fallback(self):
        script = (ROOT / "deploy" / "launch-kiosk.sh").read_text()
        self.assertIn('BROWSER_ARGS=(',script)
        self.assertIn('exec "$BROWSER" "${BROWSER_ARGS[@]}" "$URL"',script)
        self.assertIn('"$BROWSER" "${BROWSER_ARGS[@]}" "$bootstrap_url" &',script)
        self.assertIn('--user-data-dir="$PROFILE_DIR"',script)
        self.assertIn('--kiosk',script)
        self.assertIn('--ozone-platform=wayland',script)

    def test_unreachable_bootstrap_retires_browser_and_removes_form(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            runtime=root/"run"; runtime.mkdir(mode=0o700)
            token=root/"token"; token.write_text("a"*64); token.chmod(0o600)
            source=(ROOT/"deploy/launch-kiosk.sh").read_text()
            # Only substitute host-specific paths and prerequisite/ownership
            # checks in the isolated fixture; run real launcher control flow.
            source=source.replace('runtime="/run/user/$(id -u)" token_file="/etc/pi-player/mpv-token"',
                                  'runtime="$TEST_RUNTIME" token_file="$TEST_TOKEN"')
            source=source.replace('[[ -x /usr/bin/mpv && -x /usr/bin/wlrctl ]]','[[ 1 == 1 ]]')
            source=source.replace('"$(stat -c \'%u\' "$token_file")" == 0',
                                  '"$(stat -c \'%u\' "$token_file")" == "$(id -u)"')
            fixture=root/"launch.sh"; fixture.write_text(source)
            commands={
                "curl":"#!/bin/sh\nexit 0\n",
                "pgrep":"#!/bin/sh\nexit 1\n",
                "sleep":"#!/bin/sh\nexec /bin/sleep 0.03\n",
                "chromium":"""#!/bin/bash
url="${@: -1}"
printf '%s\\n' "$url" >> "$TEST_LOG"
if [[ "$url" == file://* ]]; then
    exec /bin/sleep 30
fi
exit 0
"""
            }
            for name, code in commands.items():
                path=root/name; path.write_text(code); path.chmod(0o755)
            env={**os.environ,"PATH":str(root)+os.pathsep+os.environ["PATH"],
                 "TEST_RUNTIME":str(runtime),"TEST_TOKEN":str(token),"TEST_LOG":str(root/"calls"),
                 "PI_PLAYER_CHROMIUM_PROFILE":str(root/"profile"),
                 "PI_PLAYER_URL":"http://127.0.0.1:8000/player"}
            result=subprocess.run(["bash",str(fixture)],env=env,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual((root/"calls").read_text().splitlines(),[
                "file://"+str(runtime/"pi-player-mpv-bootstrap.html"),"http://127.0.0.1:8000/player"])
            self.assertFalse((runtime/"pi-player-mpv-bootstrap.html").exists())
            self.assertNotIn("a"*64,(root/"calls").read_text()+result.stderr)

if __name__ == "__main__":
    unittest.main()
