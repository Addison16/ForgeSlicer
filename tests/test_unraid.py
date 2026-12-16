"""Run the host commands with private paths and a disposable Docker stand-in."""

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
  "compose version"|"compose --profile studio config --quiet") ;;
  "compose --profile studio ps -q studio"|"compose --profile studio ps --all -q studio") if [[ $MODE != web ]]; then echo desk; fi ;;
  "compose --profile studio ps -q forgeslice") echo web ;;
  "inspect --format {{.Image}} web") echo old ;;
  "inspect --format "*".Mounts"*) echo "$PWD/volume" ;;
  *"app.updates reserve") if [[ $MODE == busy ]]; then exit 3; fi ;;
  *"app.updates idle"|*"app.updates mark "*|*"app.updates release"|*"test -f app/updates.py") ;;
  "compose --profile studio build forgeslice") if [[ $MODE == build ]]; then exit 1; fi ;;
  "compose --profile studio up "*)
    if [[ $MODE == unhealthy && ! -e restored ]]; then exit 1; fi ;;
  "compose --profile studio stop forgeslice studio"|"compose --profile studio start forgeslice studio") ;;
  "tag old forgeslice:prior"|"compose --profile studio ps") ;;
  "tag old forgeslice:local") touch restored ;;
  *"cat old /opt/orca/forge.lock") echo "2.5.4 $(printf 'a%.0s' {1..64})" ;;
  *"web:ro --entrypoint tar old -czf - -C / data exchange")
    if [[ $MODE == full ]]; then exit 1; fi
    tar -czf - -C volume data exchange ;;
  *"desk:ro --entrypoint tar old --exclude=studio/.cache -czf - -C / studio")
    tar -czf - -C volume studio ;;
  *) echo "Unexpected docker command $*" >&2; exit 30 ;;
esac
"""


class Unraid(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = temp / "src"
        self.backups = temp / "backups"
        self.backups.mkdir()
        self.work.mkdir()
        for folder in ("tools", "docker", "volume/data", "volume/studio", "volume/exchange"):
            (self.work / folder).mkdir(mode=0o700, parents=True)
        for f in ("Dockerfile", "compose.yaml", ".env.example"):
            shutil.copyfile(ROOT / f, self.work / f)
            (self.work / f).chmod(0o600)
        self.bin = temp / "bin"
        self.bin.mkdir()
        self.plugins = temp / "plugins"
        self.plugins.mkdir()
        self.cron = self.plugins / "forgeslice/forgeslice.cron"
        script = (ROOT / "tools/unraid.sh").read_text()
        script = script.replace("/boot/config/plugins", str(self.plugins))
        script = script.replace("/usr/local/sbin/update_cron", str(self.bin / "refresh"))
        script = script.replace("$EUID == 0 && -f /etc/unraid-version", "1 == 1")
        script = script.replace("^/mnt/", f"^{temp}/")
        self.assertNotIn("/boot/", script)
        (self.work / "tools/unraid.sh").write_text(script)
        for file, body in (
            (self.bin / "docker", FAKE),
            (self.bin / "refresh", "#!/bin/bash\necho refresh >> calls\n"),
            (self.work / "tools/update-orca.sh", "#!/bin/bash\necho poll >> calls\n"),
        ):
            file.write_text(body)
            file.chmod(0o700)

    def invoke(self, *args, mode="", ok=True):
        proc = subprocess.run(
            ["bash", "tools/unraid.sh", *args],
            cwd=self.work,
            env={"PATH": f"{self.bin}:{os.environ['PATH']}", "MODE": mode},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout)

    def calls(self):
        return (self.work / "calls").read_text()

    def test_managed_timer(self):
        self.invoke("timer-on")
        self.assertIn("*/5 * * * *", self.cron.read_text())
        self.assertIn("tools/update-orca.sh --poll", self.cron.read_text())
        self.invoke("timer-on")
        self.assertEqual(self.cron.read_text().count("--poll"), 1)
        self.invoke("timer-off")
        self.assertFalse(self.cron.exists())
        self.assertIn("refresh\npoll", self.calls())
        (self.work / "tools").chmod(0o777)
        self.invoke("timer-on", ok=False)
        self.cron.write_text("custom schedule")
        self.invoke("timer-off", ok=False)
        self.assertEqual(self.cron.read_text(), "custom schedule")

    def test_desktop_default_and_web_only(self):
        self.invoke("install", mode="web")
        self.assertIn("--wait-timeout 240 forgeslice studio", self.calls())
        self.invoke("install", "--web-only", ok=False)
        self.invoke("install", "--web-only", mode="web")
        self.assertIn("--wait-timeout 240 forgeslice\n", self.calls())

    def test_registry_preserves_deployment(self):
        self.invoke("install", mode="registry", ok=False)
        self.invoke("timer-on", mode="registry", ok=False)
        self.assertNotIn("build forgeslice", self.calls())
        self.assertNotIn("compose --profile studio up ", self.calls())
        self.assertFalse(self.cron.exists())

    def test_install_and_recovery(self):
        self.invoke("install", "--bind", "0.0.0.0", ok=False)
        self.assertFalse((self.work / ".env").exists())
        self.invoke("install", "--bind", "192.168.1.3", "--studio")
        saved = (self.work / ".env").read_text()
        self.assertIn("FORGESLICE_BIND=192.168.1.3", saved)
        self.invoke("install", mode="unhealthy", ok=False)
        self.assertIn("app.updates mark restored", self.calls())
        self.assertEqual((self.work / ".env").read_text(), saved)

    def test_backup_and_restart(self):
        self.invoke("backup", self.backups)
        out = next(self.backups.glob("ForgeSlice-*"))
        manifest = (out / "SHA256SUMS").read_text()
        for part in ("workshop.tar.gz", "desktop.tar.gz", "orca.local"):
            self.assertIn(part, manifest)
        self.assertIn("app.updates release", self.calls())

    def test_busy_and_failed_backup(self):
        self.invoke("backup", self.backups, mode="busy", ok=False)
        self.assertNotIn("stop forgeslice", self.calls())
        self.assertFalse(list(self.backups.iterdir()))
        self.invoke("backup", self.backups, mode="full", ok=False)
        self.assertIn("start forgeslice studio", self.calls())
        self.assertIn("app.updates release", self.calls())
        self.assertFalse(list(self.backups.glob("*/SHA256SUMS")))
