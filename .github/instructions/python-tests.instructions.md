---
applyTo: 'tests/**/*.py'
---
# Python test instructions

- Use only synthetic SQL, table names, column names, and literal values.
- Keep tests independent of Spark, Databricks credentials, and Unity Catalog.
- Reuse the existing `c(sql)` helper pattern for `prod.gold` qualification behavior.
- Assert public `ViewProfile` fields and stable category constants rather than implementation details.
- Add focused tests for one classification or parsing regression; do not broaden fixtures with unrelated behavior.
- Run `python -m pytest tests/step1_inventory/test_view_classifier.py` for the focused file, then `python -m pytest` for the full suite.
- If a test exposes a real customer view pattern or literal identifier, replace it with a synthetic equivalent before committing.
