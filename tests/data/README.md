# Test data helpers

The pinned Pyodide package manifest lives in package data at
`src/totobots_pub/data/pyodide_manifest.json` (shipped in the wheel).

Refresh it with:

```bash
python tests/data/refresh_pyodide_manifest.py
# or:
TOTOBOTS_REFRESH_PYODIDE_MANIFEST=1 pytest tests/test_import_safety.py
```
