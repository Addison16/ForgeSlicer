"""Exercise the actual host script's command order without touching a Docker host."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE = r"""#!/bin/bash
set -eu
echo "$*" >> calls
case "$*" in
  "compose --profile studio config --images forgeslice")
    if [[ $MODE == registry ]]; then echo ghcr.io/addison16/forgeslicer:latest; else echo forgeslice:local; fi ;;
  "compose --profile studio ps -q studio") if [[ ${DESK:-} ]]; then echo desk; fi ;;
  "compose --profile studio ps -q forgeslice") echo web ;;
  *"app.updates plan "*)
    if [[ $MODE != cancel || ! -e built ]]; then echo "${PLAN:-update 2.5.5}"; fi ;;
  *"app.updates reserve") if [[ $MODE == busy ]]; then exit 3; fi ;;
  *"app.updates mark "*|*"app.updates idle"|*"app.updates pause-auto") ;;
  *"app.updates latest") echo "2.5.5 $(printf 'b%.0s' {1..64})" ;;
  *"cat old /opt/orca/forge.lock") echo "2.5.4 $(printf 'a%.0s' {1..64})" ;;
  *"cat new /opt/orca/forge.lock") echo "2.5.5 $(printf 'b%.0s' {1..64})" ;;
  *"cat forgeslice:previous /opt/orca/forge.lock") echo "2.5.3 $(printf 'c%.0s' {1..64})" ;;
  "image inspect forgeslice:previous") ;;
  "image inspect --format {{.Id}} forgeslice:candidate") echo new ;;
  "image inspect --format {{.Id}} forgeslice:previous") echo backup ;;
  "inspect --format {{.Image}} web") cat current ;;
  "build --target production "*)
    if [[ $MODE == badbuild ]]; then exit 1; fi
    touch built ;;
  "tag "*" forgeslice:local") echo "$2" > pending ;;
  "tag old forgeslice:prior"|"tag old forgeslice:previous") ;;
  "compose --profile studio up "*)
    cp pending current
    if [[ $MODE == unhealthy && $(cat current) == new ]]; then exit 1; fi ;;
  *) echo "Unexpected docker call $*" >&2; exit 30 ;;
esac
"""


class HostScript(unittest.TestCase):
    def simulate(self, mode, **env):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "tools").mkdir()
        (folder / "docker").mkdir()
        (folder / "bin").mkdir()
        binary = folder / "bin/docker"
        binary.write_text(FAKE)
        binary.chmod(0o700)
        shutil.copy(ROOT / "tools/update-orca.sh", folder / "tools")
        (folder / "current").write_text("old")
        run = subprocess.run(
            ["bash", "tools/update-orca.sh", "--poll"],
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=8,
            env=dict(env, MODE=mode, PATH=str(folder / "bin") + ":" + os.environ["PATH"]),
        )
        self.assertEqual(
            run.returncode, 1 if mode in ("unhealthy", "badbuild", "changed") else 0, run.stderr
        )
        return (
            (folder / "current").read_text().strip(),
            (folder / "calls").read_text(),
            folder / "docker/orca.local",
        )

    def test_registry_ignores_stale_local_timer(self):
        image, calls, pin = self.simulate("registry")
        self.assertEqual(image, "old")
        self.assertNotIn("app.updates plan", calls)
        self.assertNotIn("build --target", calls)
        self.assertFalse(pin.exists())

    def test_real_script_order_and_pinning(self):
        image, calls, pin = self.simulate("ok", DESK="1")
        self.assertEqual(image, "new")
        self.assertTrue(pin.read_text().startswith("2.5.5 "))
        self.assertLess(calls.index("build --target production"), calls.index("app.updates reserve"))
        self.assertLess(calls.index("app.updates reserve"), calls.index("tag new forgeslice:local"))
        self.assertIn("--wait-timeout 180 forgeslice studio", calls)
        self.assertIn("app.updates mark done 2.5.4", calls)

    def test_bad_health_restores_last_image(self):
        image, calls, pin = self.simulate("unhealthy")
        self.assertEqual(image, "old")
        self.assertTrue(pin.read_text().startswith("2.5.4 "))
        self.assertIn("app.updates mark restored", calls)

    def test_failed_or_changed_build_never_restarts(self):
        for mode in ("busy", "badbuild", "cancel", "changed"):
            image, calls, pin = self.simulate(
                mode, PLAN="update 2.5.6" if mode == "changed" else "update 2.5.5"
            )
            self.assertEqual(image, "old")
            self.assertNotIn("--force-recreate", calls)
            self.assertFalse(pin.exists())

    def test_rollback_and_automatic_pause(self):
        image, calls, pin = self.simulate("ok", PLAN="rollback 2.5.3")
        self.assertEqual(image, "backup")
        self.assertTrue(pin.read_text().startswith("2.5.3 "))
        self.assertNotIn("app.updates latest", calls)
        image, calls, pin = self.simulate("ok", DESK="1", PLAN="auto 2.5.5")
        self.assertEqual(image, "old")
        self.assertNotIn("--force-recreate", calls)
