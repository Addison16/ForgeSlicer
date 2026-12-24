"""Apply filesystem restrictions only to the bundled desktop and its children."""

import os
from pathlib import Path

from landlock import FSAccess, Ruleset


def restrict():
    home = Path.home()
    if home.is_symlink() or not home.is_dir():
        raise ValueError("Invalid desktop home")
    rules = Ruleset()
    read = FSAccess.READ_FILE | FSAccess.READ_DIR | FSAccess.EXECUTE
    rules.allow("/usr", "/opt", "/etc", "/proc", "/sys", "/var", "/run", "/srv/forgeslice/app", rules=read)
    rules.allow(home, "/tmp", "/exchange", "/dev")
    rules.apply()


if __name__ == "__main__":
    restrict()
    os.execl("/usr/bin/dbus-run-session", "dbus-run-session", "--", "/bin/bash", "/opt/desktop.sh")
