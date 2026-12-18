"""Best-effort detection of running processes (Steam client, games).

Used only to show helpful warnings around installation: a running Steam
client keeps the schema in memory and may overwrite ``appcache\\stats`` from
Steam servers on its next online start.  Detection never raises.
"""

from __future__ import annotations

import os
import subprocess
from typing import Optional

__all__ = ["is_process_running", "is_steam_running"]


def _windows_tasklist(image_name: str) -> Optional[bool]:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        completed = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH", "/FO", "CSV"],
            capture_output=True,
            timeout=4,
            creationflags=flags if os.name == "nt" else 0,
        )
        if completed.returncode != 0:
            return None
        raw = completed.stdout or b""
        text = raw.decode("oem", errors="replace") if os.name == "nt" else raw.decode("utf-8", errors="replace")
        # Localized tasklist always prints the image name in ASCII in CSV rows.
        return image_name.lower() in text.lower()
    except (OSError, subprocess.SubprocessError):
        return None


def _posix_pgrep(name: str) -> Optional[bool]:
    try:
        completed = subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=3)
        if completed.returncode == 0:
            return True
        if completed.returncode == 1:
            return False
        return None
    except (OSError, subprocess.SubprocessError):
        return None


def is_process_running(image_name: str) -> bool:
    """Return True if a process with the given executable name looks active.

    Returns False when the check cannot be performed (never raises): a false
    negative only means a possible warning is not shown.
    """
    if not image_name:
        return False
    if os.name == "nt":
        result = _windows_tasklist(image_name)
    else:
        result = _posix_pgrep(os.path.splitext(image_name)[0])
    return bool(result)


def is_steam_running() -> bool:
    """True when the Steam client process (``steam.exe`` / ``steam``) is running."""
    return is_process_running("steam.exe" if os.name == "nt" else "steam")
