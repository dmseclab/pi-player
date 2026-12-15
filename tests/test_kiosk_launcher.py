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

    def exercise(self,mode,inventory="clear",direct=False):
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
                "curl":"""#!/bin/bash
case "$*" in
  *api/player/watchdog*)
    if [[ -f "$TEST_RUNTIME/ack" ]]; then
      printf '{"startup_attempt":"%s"}' "$(cat "$TEST_RUNTIME/ack")"
    else
      printf '{"startup_attempt":"00000000000000000000000000000000"}'
    fi ;;
  *http_code*) printf '%s' "$TEST_HTTP_STATUS" ;;
  *) exit 0 ;;
esac
""",
                "pgrep":"""#!/bin/bash
case "$TEST_INVENTORY" in
  initial-error) exit 2 ;;
  fallback-error) [[ -f "$TEST_LOG" ]] && exit 2 ;;
  residual) [[ -f "$TEST_LOG" ]] && exit 0 ;;
esac
exit 1
""",
                "sleep":"#!/bin/sh\nexec /bin/sleep 0.03\n",
                "chromium":"""#!/bin/bash
url="${@: -1}"
printf '%s\\n' "$url" >> "$TEST_LOG"
if [[ "$url" == file://* ]]; then
    form="${url#file://}"
    if [[ "$TEST_MODE" == ready ]]; then
      python3 -c 'import re,sys; print(re.search("attempt=([a-f0-9]{32})",open(sys.argv[1]).read()).group(1))' "$form" > "$TEST_RUNTIME/ack"
      rm "$form"
      exec /bin/sleep 0.4
    fi
    if [[ "$TEST_MODE" == consumed || "$TEST_MODE" == early ]]; then
      rm "$form"
      [[ "$TEST_MODE" == early ]] && exit 0
    fi
    exec /bin/sleep 30
fi
exit 0
"""
            }
            for name,code in commands.items():
                path=root/name; path.write_text(code); path.chmod(0o755)
            env={**os.environ,"PATH":str(root)+os.pathsep+os.environ["PATH"],
                 "TEST_RUNTIME":str(runtime),"TEST_TOKEN":str(token),"TEST_LOG":str(root/"calls"),
                 "TEST_MODE":mode,"TEST_INVENTORY":inventory,"TEST_HTTP_STATUS":"307" if direct else "200",
                 "PI_PLAYER_CHROMIUM_PROFILE":str(root/"profile"),
                 "PI_PLAYER_URL":"http://127.0.0.1:8000/player"}
            result=subprocess.run(["bash",str(fixture)],env=env,capture_output=True,text=True,timeout=10)
            calls=(root/"calls").read_text().splitlines() if (root/"calls").exists() else []
            self.assertFalse((runtime/"pi-player-mpv-bootstrap.html").exists())
            self.assertNotIn("a"*64,"\n".join(calls)+result.stderr)
            return result,calls,"file://"+str(runtime/"pi-player-mpv-bootstrap.html")

    def test_unreachable_consumed_and_early_exit_all_fall_back(self):
        for mode in ("unreachable","consumed","early"):
            with self.subTest(mode=mode):
                result,calls,form=self.exercise(mode)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertEqual(calls,[form,"http://127.0.0.1:8000/player?mpv=off"])

    def test_acknowledged_attempt_keeps_browser(self):
        result,calls,form=self.exercise("ready")
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(calls,[form])

    def test_unknown_or_residual_inventory_refuses_duplicate(self):
        for inventory in ("initial-error","fallback-error","residual"):
            with self.subTest(inventory=inventory):
                result,calls,form=self.exercise("early",inventory)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(calls,[] if inventory=="initial-error" else [form])

    def test_direct_display_skips_bootstrap(self):
        result,calls,_=self.exercise("unreachable",direct=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(calls,["http://127.0.0.1:8000/player"])

if __name__ == "__main__":
    unittest.main()
