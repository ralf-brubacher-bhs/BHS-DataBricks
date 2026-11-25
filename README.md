# BHS Databricks: Platinum Layer

Deliverables for the redesign of the client's Databricks reporting layer. The client is a US healthcare company, so everything here is written with HIPAA in mind (see [Data protection](#data-protection-hipaa)).

The current gold layer has grown hundreds of views, many of them only filtered copies of the same tables, with redundant dimensions and no clear source of truth. The approved plan (October 2026) adds a curated **platinum** layer in four steps:

1. **Inventory** every view automatically (Unity Catalog metadata, sqlglot parsing, lineage and query history). *Code in this repository.*
2. **Model** conformed star dimensions materialized as tables, plus 1:1 domain extension tables, each with an owner.
3. **Certify** a small set of views in Unity Catalog and move audience filters to Power BI RLS and perspectives.
4. **Pilot** one domain and one semantic model, then migrate consumers and deprecate the old views.

## Repository layout

```text
BHS-DataBricks/
├── README.md                     This file
├── pyproject.toml                Project metadata, pinned dependency, pytest config
├── requirements.txt              Runtime dependency (sqlglot, pinned)
├── requirements-dev.txt          Runtime + test dependencies
├── .gitignore                    Includes HIPAA rules: no data extracts or exports
├── ci/github-actions-tests.yml   CI: unit tests + doctests on every pull request
│                                 (move to .github/workflows/tests.yml when you create the Git repo)
├── docs/
│   ├── markdown/                 Source documents (Markdown, best for Git and review)
│   │   ├── 01_databricks_agents_basic_guide.md
│   │   ├── 02_powerbi_security_rls_ols_pii_phi_masking.md
│   │   └── 03_step1_view_inventory_implementation_guide.md
│   └── word/                     Same documents as .docx for sharing with the client
├── src/
│   └── step1_inventory/
│       ├── 01_view_inventory.py  Databricks notebook (source format)
│       └── view_classifier.py    Pure-Python sqlglot classifier used by the notebook
└── tests/
    └── step1_inventory/
        └── test_view_classifier.py  pytest unit tests (synthetic SQL only)
```

The notebook and `view_classifier.py` stay in the same folder on purpose: the notebook runs `from view_classifier import classify_view`, which in Databricks only works when the module sits next to the notebook in a Git folder or workspace folder. Tests live in `tests/` and reach the module through `pythonpath` in `pyproject.toml`.

## Documents

| # | Document | What it covers | Online version |
| --- | --- | --- | --- |
| 01 | Agents on Databricks: a basic guide | Agent Bricks, Genie Agents, custom agents, tools, lifecycle, and how agents fit the platinum layer | [Open](https://claude.ai/artifact/QbqBv4gBrM1d19JySrF22d) |
| 02 | Security for Power BI on Databricks: RLS, OLS and PII/PHI masking | Which identity Unity Catalog sees per Power BI mode, UC row filters and ABAC masks, Power BI RLS/OLS, recommended design | [Open](https://claude.ai/artifact/1ub1HFxNWj3oEseMwRGAAW) |
| 03 | Step 1 View Inventory: Implementation Guide | Prerequisites, grants, deployment, scheduling, output tables, HIPAA controls, validation queries, troubleshooting, cost | [Open](https://claude.ai/artifact/LTxh3B22vaaLMJabGzvK4L) |

The online versions are the living copies and include interactive diagrams, which the Markdown and Word exports replace with a short note and a link. Exported on 2026-11-25.

**Path note for document 03.** The guide was written against the original folder `platinum/step1_inventory/`. In this repository the same files are split into `src/step1_inventory/` (notebook + classifier) and `tests/step1_inventory/` (tests). When you follow the guide, use `src/step1_inventory/01_view_inventory.py` as the notebook path (for example in a bundle's `notebook_path`) and run tests from the repository root as shown below.

## Quick start: run the tests

No Spark is needed; the tests cover the classifier only.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

Expected result: `10 passed` (8 unit tests and 2 doctest items covering 4 docstring examples).

## Running the inventory in Databricks

Summary of document 03:

1. Push this repository to the client's Git provider and add it to the workspace as a **Git folder**.
2. Open `src/step1_inventory/01_view_inventory.py`; Databricks shows it as a notebook.
3. Run it interactively on one catalog first, with `output_catalog` set to a restricted governance catalog (not `main`).
4. Validate the results with the four queries in document 03, then schedule it weekly as a job that runs as a service principal.

The notebook has not yet been run in the client workspace; only the classifier is tested locally.

## Data protection (HIPAA)

- **No PHI or PII in this repository.** Test SQL is synthetic. Never paste real view definitions whose filters contain member IDs, names or other identifiers into tests or documents.
- **The notebook reads metadata only**, never the rows inside the views. It stores audit data only as aggregates (counts, last read time), never user identities or statement text.
- **Outputs are sensitive.** `view_inventory` and `view_redundancy` contain view SQL (possible PHI in literal filters) and owner e-mails (PII). Write them to a dedicated governance catalog, grant read access only to the governance and platform groups, and keep them out of Power BI models and Genie spaces.
- **Don't export results locally.** `.gitignore` blocks common extract formats (`*.csv`, `*.parquet`, `*.xlsx`, `data/`, `exports/`) as a safety net. This folder lives in OneDrive: keep it free of any client data, since synced copies sit outside the client's governed environment.
- **Secrets** (tokens, service principal credentials) belong in Databricks secret scopes or the CI secret store, never in files here.

## Cost and ROI

| Item | Direction | Notes |
| --- | --- | --- |
| Organizing this repository | One-time, near zero | No new tools or licenses; uses Git, pytest and GitHub Actions (free tier is enough for this test suite) |
| CI test run | Negligible | Under a minute per pull request; no Databricks compute involved |
| Weekly inventory job | Small increase | One short serverless run that reads only metadata; measure it in `system.billing.usage` (query in document 03) |
| Onboarding and review time | Decrease | One versioned place for code, tests and documents instead of scattered files and links |
| Risk of shipping a broken classifier | Decrease | CI blocks merges that break classification, which would otherwise mislabel views slated for deprecation |
| Retiring unused and duplicate views | Decrease (main return) | Fewer objects to maintain, grant and include in HIPAA access reviews |

## Status

| Step | Status |
| --- | --- |
| 1. View inventory | Code and tests ready; first run in the client workspace pending |
| 2. Conformed model + extensions | Not started |
| 3. Certified views + Power BI RLS | Design documented (document 02) |
| 4. Pilot domain | Not started |

Open question: which client semantic models use Import versus DirectQuery. The answer decides where audience filtering lives (document 02).
