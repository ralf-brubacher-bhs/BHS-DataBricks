# Step 1 View Inventory: Implementation Guide

Nov 25, 2026 · @Ralf

## Overview

The inventory runs as one Databricks notebook. It reads only Unity Catalog metadata and audit system tables, never the data inside the views, and writes two Delta tables that drive the platinum migration. Expect one interactive run to validate, then a weekly scheduled job.

| File | What it is | Where it runs |
| --- | --- | --- |
| `01_view_inventory.py` | Databricks notebook (source format): collects view definitions, classifies them, joins usage, writes outputs | Databricks workspace |
| `view_classifier.py` | Pure-Python sqlglot classifier imported by the notebook | Databricks driver, and locally for tests |
| `test_view_classifier.py` | pytest unit tests for the classifier (synthetic SQL only) | Laptop or CI |

> **Diagram:** inventory data flow · 3 sources, 4 steps, 2 outputs. The interactive diagram is only available in the [online version](https://claude.ai/artifact/LTxh3B22vaaLMJabGzvK4L).

The job reads three metadata sources, classifies each view in Python on the driver, and overwrites two tables that only the governance group can read.

Outputs land in `<output_catalog>.<output_schema>`: `view_inventory` (one row per view) and `view_redundancy` (duplicate and filter-only groups). Source files are in the project folder `platinum/step1_inventory/`.

## Prerequisites

Run the notebook as a dedicated service principal that can see every catalog's metadata, read the audit system tables, and write only to the output schema. A personal account works for the first validation run, but results are limited to what that person can see.

| Area | Requirement | Who sets it up |
| --- | --- | --- |
| Unity Catalog | Workspace attached to a UC metastore | Platform admin |
| System schemas | `system.access` (lineage) enabled; `system.query` (query history) enabled if available in the account. `system.information_schema` is always on | Account or metastore admin |
| Metadata visibility | `information_schema` only returns objects the caller has privileges on. Grant `BROWSE` (or `USE CATALOG` + `USE SCHEMA`) on every catalog in scope. Verify that `view_definition` is populated (validation query 1) | Catalog owners |
| Audit read | `USE CATALOG` on `system`; `USE SCHEMA` + `SELECT` on `system.access` and `system.query` | Metastore admin |
| Output write | `USE CATALOG` + `CREATE SCHEMA` on the output catalog (or an existing schema with `CREATE TABLE`) | Catalog owner |
| Compute | Serverless notebook/job compute, or a classic cluster on DBR 14.3 LTS or later (Python 3.10+). UC access mode: standard (shared) or dedicated (single user) | Platform admin |
| Python package | `sqlglot==30.23.0`, installed by the notebook's `%pip` cell. Needs PyPI egress or a private mirror; see Troubleshooting for offline installs | Platform admin |

Example grants for a service principal (replace the names):

```sql
GRANT USE CATALOG ON CATALOG system TO `sp-platinum-inventory`;
GRANT USE SCHEMA, SELECT ON SCHEMA system.access TO `sp-platinum-inventory`;
GRANT USE SCHEMA, SELECT ON SCHEMA system.query  TO `sp-platinum-inventory`;
GRANT BROWSE ON CATALOG prod TO `sp-platinum-inventory`;   -- repeat per catalog
GRANT USE CATALOG, CREATE SCHEMA ON CATALOG governance TO `sp-platinum-inventory`;
```

Keep the sqlglot pin. Classification and fingerprints depend on its parser, so upgrade it only together with a test run.

## Where to put the files

Put all three files in the same folder of a Databricks Git folder backed by the team's repository. The notebook does `from view_classifier import classify_view`, which only works when the module sits next to the notebook.

1. Commit the folder to the client repository, for example `platinum/step1_inventory/`. Keep `__pycache__/` and `.pytest_cache/` in `.gitignore`.
2. In the workspace, open **Workspace > Create > Git folder**, and clone the repository (for example under `/Workspace/Users/<you>/` for development, or a shared `/Workspace/Shared/platinum/` folder for the production job).
3. Open `01_view_inventory.py`. Databricks recognizes the `# Databricks notebook source` header and shows it as a notebook. `view_classifier.py` and the test file stay plain workspace files.

No Git integration yet? Use **Workspace > Import** for the notebook and **Create > File** for `view_classifier.py` in the same folder. This works but loses version history, so treat it as temporary.

Do not upload the files to a UC volume or DBFS. The notebook's import relies on the notebook's folder being on `sys.path`, which Git folders and workspace files provide.

## Run the unit tests

Run the tests before every change to `view_classifier.py` and before any sqlglot upgrade. They need no Spark and finish in under a second; the current result is 8 tests and 4 docstring examples passing.

```bash
cd platinum/step1_inventory
python -m venv .venv && source .venv/bin/activate
pip install sqlglot==30.23.0 pytest
python -m pytest -q                      # 8 unit tests
python -m doctest -v view_classifier.py  # 4 docstring examples
```

In CI, run the same two commands on every pull request that touches the folder. A GitHub Actions job is enough:

```yaml
jobs:
  test-view-classifier:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: platinum/step1_inventory } }
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - run: pip install sqlglot==30.23.0 pytest
      - run: python -m pytest -q && python -m doctest view_classifier.py
```

Test data must stay synthetic. Never paste a real view definition into a test if its filters hold member IDs, names or other PHI.

## Run the notebook interactively

Do the first run interactively on one catalog, check the results, then widen the scope. Expect a few minutes for hundreds of views, mostly spent scanning system tables. This is an estimate: the notebook has not yet run in the client workspace.

1. Attach the notebook to serverless compute (or a DBR 14.3 LTS+ cluster).
2. Run the first two cells. The `%pip` cell installs sqlglot and the next cell restarts Python. This is expected; the widgets appear after the restart.
3. Set the widgets:

| Widget | Default | What to set |
| --- | --- | --- |
| `catalogs` | empty (all catalogs) | One catalog for the first run, for example `prod`. Comma-separated list later |
| `output_catalog` | `main` | A restricted governance catalog, for example `governance`. Avoid `main`, which is often readable by all workspace users (see Output tables) |
| `output_schema` | `platinum_inventory` | Keep the default unless the governance catalog has a naming standard |
| `lookback_days` | `90` | Usage window. 90 days catches quarterly Power BI reports; lineage retention limits how far back it can go |

4. Choose **Run all**. Expected output, in order: `Views found: N`, a count of views per category, an optional message if Power BI attribution is not possible, and the three summary tables at the end.
5. Check the results with the validation queries further down before scheduling.

Each run fully overwrites both output tables, so re-running is safe.

## Schedule it as a job

Once the interactive run checks out, schedule a weekly Lakeflow job that runs as the service principal. Weekly is enough because the inventory tracks a migration that moves over weeks, and each run overwrites the previous snapshot.

Deploy it with a Declarative Automation Bundle (formerly Databricks Asset Bundles) kept in the same repository, so the job definition is versioned and reviewed like the code. Minimal `databricks.yml` at the repository root:

```yaml
bundle:
  name: platinum-view-inventory

resources:
  jobs:
    view_inventory:
      name: platinum-view-inventory
      schedule:
        quartz_cron_expression: "0 0 6 ? * MON"   # Mondays 06:00
        timezone_id: America/New_York
      email_notifications:
        on_failure: [data-platform@client.example]
      tasks:
        - task_key: inventory
          notebook_task:
            notebook_path: ./platinum/step1_inventory/01_view_inventory.py
            base_parameters:
              catalogs: ""
              output_catalog: governance
              output_schema: platinum_inventory
              lookback_days: "90"
          # No cluster block: the task runs on serverless jobs compute.

targets:
  dev:
    mode: development
    default: true
  prod:
    mode: production
    run_as:
      service_principal_name: <service-principal-application-id>
```

Then deploy and trigger a first run from a terminal with the Databricks CLI:

```bash
databricks bundle validate -t prod
databricks bundle deploy   -t prod
databricks bundle run      -t prod view_inventory
```

Without bundles, create the same job in **Jobs & Pipelines > Create job**: a notebook task pointing to the Git folder, the four parameters above, serverless compute, the schedule, and **Run as** set to the service principal.

If the workspace has no serverless jobs, add a `job_clusters` entry on DBR 14.3 LTS+ and reference it from the task with `job_cluster_key`.

## Output tables and HIPAA access controls

Treat the output schema as sensitive. View SQL can embed literal identifiers (for example `WHERE member_id = '...'`), and `owner` holds workforce email addresses, so the outputs carry possible PHI and PII even though no patient rows are read.

| Table | Grain | Key columns | Sensitive columns |
| --- | --- | --- | --- |
| `view_inventory` | One row per view | `view_full_name`, `category`, `source_tables`, `source_views`, `logic_features`, `computed_columns`, `fingerprint`, `reads`, `powerbi_reads`, `unused`, `reads_from_view`, `duplicate_group_size`, `analyzed_at` | `view_definition`, `filter_sql` (possible PHI); `owner` (PII) |
| `view_redundancy` | One row per duplicate group (`kind = DUPLICATE_DEFINITION`) or per source table with 2+ filter-only views (`kind = FILTER_ONLY_BY_SOURCE`) | `kind`, `views`, `source_table`, `fingerprint`, `total_reads` | `filters` (possible PHI) |

Controls to apply before the first scheduled run:

- [ ] Write to a dedicated catalog such as `governance`, not `main`. In many workspaces all users can browse `main`.
- [ ] Make a governance group the owner of the schema, and grant read access only to that group and the platform team.
- [ ] Grant nothing to report consumers. Keep both tables out of Power BI semantic models and Genie spaces.
- [ ] Expose only a sanitized view (no `view_definition`, `filter_sql`, `filters`, `owner`) if a wider audience needs the counts.
- [ ] Limit Delta history, since each overwrite keeps old snapshots: set a retention period on the tables and run `VACUUM` on schedule, per the client's retention policy.
- [ ] Review access in `system.access.audit` as part of the regular HIPAA access review.

```sql
ALTER SCHEMA governance.platinum_inventory OWNER TO `data-governance`;
GRANT USE SCHEMA, SELECT ON SCHEMA governance.platinum_inventory TO `data-platform`;

-- Optional sanitized view for a wider audience
CREATE OR REPLACE VIEW governance.platinum_inventory.view_inventory_summary AS
SELECT view_full_name, catalog, schema, category, source_tables, logic_features,
       reads, powerbi_reads, unused, reads_from_view, duplicate_group_size, analyzed_at
FROM governance.platinum_inventory.view_inventory;
```

By design the notebook persists only aggregates from the audit tables. It counts `created_by` identities but does not store them, and it never reads `statement_text`. Keep these guarantees in any future change.

## Validate and read the results

Run these four checks after the first run, as the same identity that ran the notebook. They confirm the inventory is complete and correctly attributed before anyone makes deprecation decisions from it.

```sql
-- 1. Completeness: empty definitions mean the identity lacks privileges on those views
SELECT count(*) AS views,
       count_if(view_definition IS NULL OR trim(view_definition) = '') AS missing_definition
FROM governance.platinum_inventory.view_inventory;

-- 2. Parser coverage: every PARSE_ERROR needs a manual look
SELECT category, count(*) AS views
FROM governance.platinum_inventory.view_inventory
GROUP BY category ORDER BY views DESC;

-- 3. Spot check: compare five views per category against their SQL by hand
SELECT category, view_full_name, filter_sql, computed_columns, logic_features
FROM governance.platinum_inventory.view_inventory
QUALIFY row_number() OVER (PARTITION BY category ORDER BY rand()) <= 5;

-- 4. Power BI attribution: if powerbi_reads is 0 everywhere, check how Power BI identifies itself
SELECT client_application, count(*) AS statements
FROM system.query.history
WHERE start_time >= current_date() - INTERVAL 30 DAYS
GROUP BY client_application ORDER BY statements DESC;
```

Each category maps to a migration action in the approved plan:

| Category | What it means | Default action |
| --- | --- | --- |
| `FILTER_ONLY` | One table plus a WHERE clause | Replace with Power BI RLS or perspectives over one certified table. Start with the source tables at the top of `view_redundancy` |
| `PASSTHROUGH` | One table, renamed or subset columns | Point consumers at the certified table and deprecate |
| `ADDS_COLUMNS` | One table plus computed columns | Move the columns into the conformed dimension or a 1:1 domain extension table |
| `BUSINESS_LOGIC` | Joins, aggregations, windows and similar | Review with the owner, then certify or rebuild in platinum |
| `PARSE_ERROR` | sqlglot could not parse it | Review by hand |

Use the flags across all categories: `unused = true` views are the first deprecation candidates, `duplicate_group_size > 1` views can be merged, and `reads_from_view = true` marks view chains that need untangling.

## Troubleshooting

Most failures come from privileges or blocked network access, not from the code.

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `ModuleNotFoundError: view_classifier` | Module not next to the notebook, or the notebook was imported into a different folder | Keep both files in the same Git folder or workspace folder; not in DBFS or a volume |
| `%pip` hangs or fails to reach PyPI | Workspace egress blocked, common in HIPAA environments | Use the client's PyPI mirror, or upload the `sqlglot-30.23.0` wheel to a restricted UC volume and change the cell to `%pip install /Volumes/<catalog>/<schema>/<volume>/<wheel>.whl` |
| `Views found: 0` or far fewer than expected | Identity lacks `BROWSE` / `USE` on the catalogs, or the `catalogs` widget has a typo | Fix grants (Prerequisites), check the widget value; it is lower-cased before matching |
| Many empty `view_definition` values | Identity can see the view but not its definition | Run as the service principal with the grants above; confirm with validation query 1 |
| `TABLE_OR_VIEW_NOT_FOUND` on `system.access.table_lineage` or `system.query.history` | System schema not enabled, or no `SELECT` grant | Ask a metastore admin to enable the schema and grant access |
| "table\_lineage does not expose statement\_id" message | Older lineage schema in this workspace | Expected fallback: total reads are reported, `powerbi_reads` stays 0 |
| `powerbi_reads` is 0 for every view | Power BI connects with a `client_application` string the regex `power ?bi` misses, or uses Import mode refreshes outside the lookback window | Run validation query 4 and adjust the regex in section 3 of the notebook if needed |
| Many `PARSE_ERROR` rows | Databricks SQL features sqlglot does not support yet | Review by hand; if a pattern repeats, add a failing unit test before changing the classifier |
| A view looks `unused` but a business owner says it is used | Read happened before the lookback window (annual or quarterly reports), or through a path lineage does not capture | Raise `lookback_days` for that review, and always confirm with the owner before deprecating |
| Permission denied writing the output tables | Identity lacks `CREATE SCHEMA` / `CREATE TABLE` | Grant on the governance catalog (Prerequisites) |

## Cost and ROI

Running the inventory costs little: one short serverless run a week that reads only metadata. The return comes from the views it lets the team retire. Measure the real cost after the first scheduled runs instead of relying on estimates:

```sql
SELECT usage_date, sku_name, sum(usage_quantity) AS dbus
FROM system.billing.usage
WHERE usage_metadata.job_id = '<view_inventory job id>'
GROUP BY usage_date, sku_name ORDER BY usage_date DESC;
```

| Item | Direction | Notes |
| --- | --- | --- |
| Weekly job compute | Small increase | Metadata scans only, no table data read; storage for two small tables is negligible |
| Setup effort | One-time | Grants, Git folder, bundle deploy, one validation pass: roughly 1 to 2 engineer-days (estimate) |
| Unused and duplicate views retired | Decrease | Less maintenance, fewer objects in access reviews, fewer broken Power BI refreshes after gold changes |
| Filter-only views replaced by RLS | Decrease | One certified table per subject instead of N filtered copies; audience changes move to Power BI roles |
| HIPAA audit scope | Decrease | Fewer views holding PHI means fewer objects to grant, review and evidence |

Illustrative example, with numbers to be replaced by the first run: if the client has 400 views and 30% come back `unused`, retiring 120 views at about 1 hour of upkeep each per quarter saves around 120 engineer-hours a quarter. That pays back the setup effort within the first quarter, while the job's compute cost stays a small, measurable line in `system.billing.usage`.
