"""Shared pytest configuration for totobots-pub tests."""

from __future__ import annotations

import os

# Silence the import-time compatibility nudge during the normal test suite.
# Dedicated nudge tests call maybe_warn_compatibility_marker(force=True) directly.
os.environ.setdefault("TOTOBOTS_SKIP_COMPAT_CHECK", "1")
