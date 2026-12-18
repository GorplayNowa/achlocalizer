#!/usr/bin/env python3
"""PyInstaller entry point for the windowed GUI build."""
import sys

from achlocalizer.ui.app import main

if __name__ == "__main__":
    sys.exit(main())
