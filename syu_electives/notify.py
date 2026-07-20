from __future__ import annotations

import platform
import subprocess
import sys


def notify(title: str, message: str, sound: bool = True) -> None:
    if sound:
        sys.stdout.write("\a")
        sys.stdout.flush()
    if platform.system() != "Darwin":
        return
    script = """
on run argv
  display notification (item 2 of argv) with title (item 1 of argv)
end run
"""
    try:
        subprocess.run(
            ["osascript", "-e", script, title[:80], message[:240]],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass

