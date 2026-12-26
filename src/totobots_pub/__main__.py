"""Allow ``python -m totobots_pub`` to invoke the diagnostic CLI."""

from __future__ import annotations

import sys

from totobots_pub.cli import main

if __name__ == "__main__":
    sys.exit(main())
