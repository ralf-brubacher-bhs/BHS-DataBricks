"""Unit tests for ``view_classifier``.

Run locally (no Spark needed) from the repository root:

    pip install -r requirements-dev.txt
    python -m pytest

``pyproject.toml`` puts ``src/step1_inventory`` on ``sys.path`` for pytest, so
``view_classifier`` imports the same way it does next to the notebook in Databricks.

All table, column and literal values below are synthetic. Never paste real view
definitions containing patient/member identifiers or other PHI into tests.
"""
from view_classifier import (ADDS_COLUMNS, BUSINESS_LOGIC, FILTER_ONLY, PARSE_ERROR,
                             PASSTHROUGH, classify_view)


def c(sql):
    """Classify ``sql`` as if the view lived in ``prod.gold`` (mirrors the notebook call)."""
    return classify_view(sql, default_catalog="prod", default_schema="gold")


def test_filter_only_star():
    """SELECT * + WHERE over one table is FILTER_ONLY and the source gets fully qualified."""
    p = c("SELECT * FROM dim_patient WHERE state = 'TX'")
    assert p.category == FILTER_ONLY
    assert p.source_tables == ["prod.gold.dim_patient"]
    assert p.select_star and p.has_filter


def test_filter_only_with_renames():
    """Renaming a column (id -> patient_id) is not a computed column; still FILTER_ONLY."""
    p = c("SELECT id AS patient_id, name FROM gold.dim_patient WHERE is_active = true")
    assert p.category == FILTER_ONLY
    assert p.renamed_columns == 1


def test_passthrough():
    """No WHERE, no computed columns, single source -> PASSTHROUGH."""
    assert c("SELECT * FROM prod.gold.dim_provider").category == PASSTHROUGH


def test_adds_columns():
    """Expressions in the projection -> ADDS_COLUMNS, reported by output alias, WHERE kept."""
    p = c("SELECT *, upper(name) AS name_upper, CAST(created_on AS DATE) AS d "
          "FROM dim_patient WHERE x > 1")
    assert p.category == ADDS_COLUMNS
    assert p.computed_columns == ["name_upper", "d"] and p.has_filter


def test_join_is_logic():
    """A JOIN is business logic, and every joined table is listed as a source."""
    p = c("SELECT a.*, b.region FROM dim_patient a JOIN dim_geography b ON a.geo_id = b.id")
    assert p.category == BUSINESS_LOGIC and "join" in p.logic_features
    assert p.source_tables == ["prod.gold.dim_geography", "prod.gold.dim_patient"]


def test_aggregation_window_union_cte():
    """GROUP BY, window functions, UNION and CTEs are all business logic; CTEs are not sources."""
    assert "aggregation" in c("SELECT state, count(*) FROM dim_patient GROUP BY state").logic_features
    assert "window" in c("SELECT *, row_number() OVER (PARTITION BY id ORDER BY f) rn FROM t").logic_features
    assert c("SELECT * FROM a UNION ALL SELECT * FROM b").category == BUSINESS_LOGIC
    p = c("WITH x AS (SELECT * FROM dim_patient) SELECT * FROM x WHERE id > 0")
    assert p.category == BUSINESS_LOGIC and p.source_tables == ["prod.gold.dim_patient"]


def test_fingerprint_ignores_formatting_and_qualification():
    """Same logic written with different casing, whitespace and qualification -> same fingerprint."""
    a = c("select * from dim_patient where state='TX'")
    b = classify_view("SELECT *\nFROM   prod.gold.DIM_PATIENT\nWHERE state = 'TX'")
    assert a.fingerprint == b.fingerprint


def test_parse_error():
    """Invalid or empty SQL is reported as PARSE_ERROR instead of raising."""
    assert c("SELEC * FRM").category == PARSE_ERROR
    assert c("").category == PARSE_ERROR
