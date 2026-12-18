#!/usr/bin/env python3
"""PyInstaller entry point for the console CLI build (achloc.exe)."""
import sys

from achlocalizer.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
