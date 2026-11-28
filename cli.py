"""Backwards-compatibility CLI shim — delegates to `lupine.cli`."""

import sys

from lupine.cli import main

if __name__ == "__main__":
    sys.exit(main())
