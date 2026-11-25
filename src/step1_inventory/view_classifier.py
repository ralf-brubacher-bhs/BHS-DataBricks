"""Static classifier for Databricks SQL view definitions, built on sqlglot.

Purpose
-------
Step 1 of the platinum-layer program is an automated inventory of every view in
Unity Catalog. This module answers one question per view, *without executing
it*: "what does this view actually do on top of its source tables?" The answer
drives the migration plan:

* Views that only filter a single table are candidates to be replaced by Power BI
  RLS / perspectives over one certified table.
* Views that only add columns are candidates to be folded into a conformed
  dimension or a 1:1 domain extension table.
* Views with real business logic must be reviewed and, if kept, certified.

Categories (values of ``ViewProfile.category``)
-----------------------------------------------
FILTER_ONLY     Single source, no computed columns, has a WHERE clause.
PASSTHROUGH     Single source, no WHERE and no computed columns
                (``SELECT *``, column renames, or a column subset).
ADDS_COLUMNS    Single source with at least one computed column (may also have a WHERE).
BUSINESS_LOGIC  Joins, aggregations, window functions, UNION/INTERSECT/EXCEPT, CTEs,
                subqueries, DISTINCT, PIVOT, LATERAL/EXPLODE, QUALIFY, HAVING, or more
                than one source table.
PARSE_ERROR     sqlglot could not parse the definition (or it was empty / not a query).

Design notes
------------
* Pure functions with no Spark dependency, so the logic is unit-testable locally
  (see ``test_view_classifier.py``) and runs on the Databricks driver.
* Classification is purely syntactic. It does not resolve whether a source is a
  table or another view; the notebook does that afterwards (``source_views``).
* The precedence is: any logic feature or != 1 source -> BUSINESS_LOGIC, then
  computed columns -> ADDS_COLUMNS, then WHERE -> FILTER_ONLY, else PASSTHROUGH.

HIPAA / PHI note
----------------
View definitions may contain literal values in filters (for example
``WHERE member_id = '...'``). ``filter_sql`` returns that predicate verbatim, so any
table that persists these profiles must be access-controlled like the source data
(restricted to the platform/governance team). This module itself does not log or
transmit anything.

Example
-------
>>> p = classify_view("SELECT * FROM dim_patient WHERE state = 'TX'",
...                   default_catalog="prod", default_schema="gold")
>>> p.category, p.source_tables
('FILTER_ONLY', ['prod.gold.dim_patient'])
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field

import sqlglot
from sqlglot import exp

#: sqlglot dialect used for both parsing and re-rendering SQL.
DIALECT = "databricks"

# Category labels. They are persisted as-is in the ``view_inventory`` table and
# referenced by string in the notebook's SQL, so treat them as a stable contract.
FILTER_ONLY = "FILTER_ONLY"
PASSTHROUGH = "PASSTHROUGH"
ADDS_COLUMNS = "ADDS_COLUMNS"
BUSINESS_LOGIC = "BUSINESS_LOGIC"
PARSE_ERROR = "PARSE_ERROR"


@dataclass
class ViewProfile:
    """Result of classifying one view definition.

    The field names map 1:1 to columns of the notebook's ``PROFILE_SCHEMA``; if you
    add a field here, add it there too (``to_dict`` output is consumed by position
    of that schema).

    Attributes:
        category: One of the category constants defined in this module.
        source_tables: Sorted, lower-cased, fully qualified names
            (``catalog.schema.table``) of every table/view referenced, excluding CTEs.
        logic_features: Names of the constructs that make the view BUSINESS_LOGIC
            (e.g. ``"join"``, ``"aggregation"``, ``"window"``, ``"subquery"``,
            ``"2_sources"``). Empty for the simple categories.
        has_filter: True when the top-level SELECT has a WHERE clause.
        filter_sql: Normalized SQL of the top-level WHERE predicate, or None.
            May contain literal values (see the PHI note in the module docstring).
        projected_columns: Number of projected expressions in the top-level SELECT,
            or None when the projection contains ``*`` (column count is unknown
            without the source schema).
        computed_columns: Output names of projections that are expressions rather
            than plain column references (``upper(x) AS x_upper`` -> ``"x_upper"``).
        renamed_columns: Count of plain column references aliased to a different name.
        select_star: True when the projection includes ``*`` or ``t.*``.
        fingerprint: First 16 hex chars of the SHA-256 of the normalized,
            fully qualified SQL. Identical fingerprints mean duplicate definitions
            regardless of formatting, casing or table qualification.
        error: Parser error message (truncated to 500 chars) for PARSE_ERROR.
    """

    category: str
    source_tables: list[str] = field(default_factory=list)
    logic_features: list[str] = field(default_factory=list)
    has_filter: bool = False
    filter_sql: str | None = None
    projected_columns: int | None = None
    computed_columns: list[str] = field(default_factory=list)
    renamed_columns: int = 0
    select_star: bool = False
    fingerprint: str | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        """Return the profile as a plain dict (used to build the Spark DataFrame)."""
        return asdict(self)


def _qualify_tables(tree: exp.Expression, default_catalog: str | None, default_schema: str | None,
                    cte_names: set[str]) -> None:
    """Fill in missing catalog/schema on unqualified table references, in place.

    Views are often written with one- or two-part names that depend on the view's
    own catalog/schema. Qualifying them makes source names comparable across views
    and makes the fingerprint independent of how the author qualified the tables.

    Args:
        tree: Parsed statement; modified in place.
        default_catalog: Catalog of the view being classified (used when missing).
        default_schema: Schema of the view being classified (used when missing).
        cte_names: Lower-cased CTE names; bare references to them are left untouched
            so that a CTE is never mistaken for a physical table.
    """
    for table in tree.find_all(exp.Table):
        if not table.name or (table.name.lower() in cte_names and not table.args.get("db")):
            continue
        if not table.args.get("db") and default_schema:
            table.set("db", exp.to_identifier(default_schema))
        if not table.args.get("catalog") and default_catalog:
            table.set("catalog", exp.to_identifier(default_catalog))


def _full_name(table: exp.Table) -> str:
    """Return ``catalog.schema.table`` in lower case, skipping any missing parts."""
    parts = [table.catalog, table.db, table.name]
    return ".".join(p for p in parts if p).lower()


def _logic_features(tree: exp.Expression, root: exp.Select) -> list[str]:
    """List the business-logic constructs present anywhere in the statement.

    Any non-empty result forces the BUSINESS_LOGIC category.

    Args:
        tree: Whole parsed statement (searched recursively, including subqueries/CTEs).
        root: Top-level SELECT, used for checks that only matter at the top level
            (currently DISTINCT).

    Returns:
        Feature names in a stable order: the keys of ``checks`` that matched, then
        ``"subquery"`` and ``"distinct"`` when applicable.
    """
    # Feature name -> sqlglot node type(s) whose presence signals that feature.
    checks = {
        "join": exp.Join,
        "aggregation": (exp.AggFunc, exp.Group),
        "window": exp.Window,
        "set_operation": exp.SetOperation,
        "cte": exp.CTE,
        "pivot": exp.Pivot,
        "lateral": exp.Lateral,
        "explode": exp.Explode,
        "qualify": exp.Qualify,
        "having": exp.Having,
    }
    found = [name for name, node in checks.items() if tree.find(node)]
    # More than one SELECT node means a subquery (scalar, IN, derived table or CTE body).
    if sum(1 for _ in tree.find_all(exp.Select)) > 1:
        found.append("subquery")
    if root.args.get("distinct"):
        found.append("distinct")
    return found


def classify_view(sql: str, default_catalog: str | None = None,
                  default_schema: str | None = None) -> ViewProfile:
    """Classify a single view definition.

    Never raises for bad SQL: parse failures are returned as a PARSE_ERROR profile
    so that one broken view does not stop the inventory of hundreds of others.

    Args:
        sql: The view body as stored in ``information_schema.views.view_definition``
            (the SELECT, without ``CREATE VIEW ... AS``).
        default_catalog: Catalog that contains the view; used to qualify bare names.
        default_schema: Schema that contains the view; used to qualify bare names.

    Returns:
        A populated ``ViewProfile``.

    Examples:
        >>> classify_view("SELECT *, upper(name) AS name_upper FROM t").category
        'ADDS_COLUMNS'
        >>> classify_view("SELECT a.id FROM a JOIN b ON a.id = b.id").logic_features
        ['join']
    """
    if not sql or not sql.strip():
        return ViewProfile(category=PARSE_ERROR, error="empty definition")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except sqlglot.errors.SqlglotError as e:  # ParseError, TokenError
        return ViewProfile(category=PARSE_ERROR, error=str(e)[:500])
    if len(statements) != 1:
        return ViewProfile(category=PARSE_ERROR, error=f"expected 1 statement, got {len(statements)}")

    tree = statements[0]
    # sqlglot falls back to Command/Alias nodes for SQL it does not recognize as a query.
    if not isinstance(tree, exp.Query):
        return ViewProfile(category=PARSE_ERROR, error=f"unsupported statement: {type(tree).__name__}")
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    _qualify_tables(tree, default_catalog, default_schema, cte_names)

    sources = sorted({_full_name(t) for t in tree.find_all(exp.Table)
                      if t.name and _full_name(t) not in cte_names})
    # Fingerprint is computed after qualification so "dim_x" and "prod.gold.dim_x"
    # in the same schema hash identically; normalize=True also ignores identifier casing.
    fingerprint = hashlib.sha256(
        tree.sql(dialect=DIALECT, normalize=True, pretty=False).encode()
    ).hexdigest()[:16]

    root = tree if isinstance(tree, exp.Select) else None
    if root is None:  # Top-level UNION, VALUES, parenthesized query, etc.
        features = ["set_operation"] if isinstance(tree, exp.SetOperation) else ["subquery"]
        return ViewProfile(category=BUSINESS_LOGIC, source_tables=sources,
                           logic_features=features, fingerprint=fingerprint)

    features = _logic_features(tree, root)
    where = root.args.get("where")
    filter_sql = where.this.sql(dialect=DIALECT, normalize=True) if where else None

    # Analyze the top-level projection list.
    projections = root.expressions
    select_star = any(isinstance(p, exp.Star) or (isinstance(p, exp.Column) and p.is_star)
                      for p in projections)
    computed, renamed = [], 0
    for p in projections:
        inner = p.this if isinstance(p, exp.Alias) else p
        if isinstance(inner, (exp.Column, exp.Star)):
            # Plain column reference: counts as a rename only if the alias differs.
            if isinstance(p, exp.Alias) and p.alias.lower() != inner.name.lower():
                renamed += 1
        else:
            # Any expression (function call, CAST, literal, arithmetic, CASE...).
            computed.append(p.alias_or_name or inner.sql(dialect=DIALECT))

    # Category precedence: logic > computed columns > filter > passthrough.
    if features or len(sources) != 1:
        category = BUSINESS_LOGIC
        if len(sources) != 1 and not features:
            # e.g. implicit cross join "FROM a, b" or a SELECT with no FROM.
            features.append(f"{len(sources)}_sources")
    elif computed:
        category = ADDS_COLUMNS
    elif where is not None:
        category = FILTER_ONLY
    else:
        category = PASSTHROUGH

    return ViewProfile(
        category=category,
        source_tables=sources,
        logic_features=features,
        has_filter=where is not None,
        filter_sql=filter_sql,
        projected_columns=None if select_star else len(projections),
        computed_columns=computed,
        renamed_columns=renamed,
        select_star=select_star,
        fingerprint=fingerprint,
    )
