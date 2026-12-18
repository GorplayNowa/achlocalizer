"""Allow ``python -m achlocalizer`` to launch the GUI."""

import sys

from .ui.app import main

if __name__ == "__main__":
    sys.exit(main())
