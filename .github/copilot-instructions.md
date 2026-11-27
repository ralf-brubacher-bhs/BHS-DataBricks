# BHS Databricks project instructions

## Repository purpose

- This repository implements Step 1 of the BHS platinum-layer redesign: inventory Unity Catalog views, classify their SQL, join usage metadata, and write governance outputs.
- Read [README.md](../README.md) for the project status and workflow. Use [the implementation guide](../docs/markdown/03_step1_view_inventory_implementation_guide.md) for Databricks deployment, grants, scheduling, and validation behavior.
- Preserve the existing scope: metadata inventory and local tooling unless a request explicitly expands the platinum-layer work.

## Python and Databricks conventions

- Keep `src/step1_inventory/view_classifier.py` independent of Spark and Databricks.
- Keep `src/step1_inventory/01_view_inventory.py` compatible with a Databricks notebook source file and Databricks SQL/PySpark APIs.
- Keep `view_classifier.py` next to `01_view_inventory.py`; the notebook imports it as `from view_classifier import classify_view`.
- Use Python 3.10+ syntax and the project patterns in the existing module and tests.
- Keep `sqlglot==30.23.0` pinned unless the task explicitly upgrades it. Any parser upgrade requires updating the manifest, running all tests, and reviewing classification/fingerprint changes.
- When changing `ViewProfile`, update `PROFILE_SCHEMA` in the notebook and all tests that consume the affected fields. Category values and output column names are persisted contracts.
- Keep classifier parse failures as `PARSE_ERROR` profiles; never let one bad view raise and stop the inventory.
- Preserve stable ordering and deterministic fingerprints. Fully qualify table names for classification and sorting.

## Security and data handling

- Never add real PII or PHI to code, tests, docs, prompts, exports, logs, or example SQL. Use synthetic names and values only.
- Never read or persist view row data in the inventory notebook. Read metadata and aggregate usage only.
- Keep `view_definition`, `filter_sql`, workforce owners, and redundancy filters out of broad audiences. Do not suggest writing them to `main`, Power BI, Genie spaces, or local extracts.
- Preserve the rule that output tables may contain sensitive text and owner e-mails. Default output destinations to a restricted governance catalog.
- Do not store tokens, service-principal credentials, customer data, statement text, or workforce identities in source control. Use Databricks secret scopes or CI secrets.
- Do not weaken Unity Catalog grants, row filters, column masks, Power BI RLS/OLS, or other access controls to make a deployment easier.

## Validation

- Run `python -m pytest` from the repository root after classifier or notebook contract changes.
- The test configuration also runs doctests in `view_classifier.py`; unit tests require no Spark.
- Run targeted tests during focused edits: `python -m pytest tests/step1_inventory/test_view_classifier.py`.
- When changing SQL parsing or classification, add a synthetic failing test first or add a focused unit test that covers the behavior.
- Validate Databricks behavior with metadata privileges and synthetic or restricted client views only; do not execute inventory against real PHI as a local test.
- Do not modify generated Word documents or add data-export formats unless explicitly requested.

