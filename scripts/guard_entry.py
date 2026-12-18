#!/usr/bin/env python3
"""PyInstaller entry point for the windowed (silent) translation guard build.

Built as ``dist\\AchLocalizer-Guard\\AchLocalizer-Guard.exe`` and
registered in HKCU Run by ``achloc guard --install-autostart``.
"""

import sys

from achlocalizer.steam.guard import main

if __name__ == "__main__":
    sys.exit(main())
