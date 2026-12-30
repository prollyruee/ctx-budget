"""Allow running the package via ``python3 -m ctx_budget``."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
