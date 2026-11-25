# Databricks notebook source
# MAGIC %md
# MAGIC # Step 1 · View inventory and diagnosis
# MAGIC
# MAGIC Classifies every Unity Catalog view by its definition and joins that with actual usage (lineage + query history).
# MAGIC The output tells us which views are pure filters, pure pass-throughs, column add-ons or real business logic,
# MAGIC which ones nobody reads, which ones Power BI reads, and which ones are exact duplicates.
# MAGIC
# MAGIC **Requirements**
# MAGIC - Unity Catalog with system tables enabled (`system.access`, `system.query`).
# MAGIC - `SELECT` on `system.information_schema`, `system.access.table_lineage` and `system.query.history`.
# MAGIC - `view_classifier.py` in the same folder as this notebook (Git folder or workspace files).
# MAGIC - Permission to create a schema and tables in `output_catalog`.
# MAGIC
# MAGIC **Outputs** (in `output_catalog.output_schema`)
# MAGIC - `view_inventory`: one row per view, with category, sources, filter, computed columns and usage.
# MAGIC - `view_redundancy`: groups of duplicate views (same normalized definition) and filter-only views grouped by source table.
# MAGIC
# MAGIC **HIPAA / PHI handling**
# MAGIC - Both output tables contain `view_definition` and `filter_sql`, which can include literal identifiers
# MAGIC   (e.g. `WHERE member_id = '...'`). Treat the output schema as sensitive: grant it only to the platform /
# MAGIC   data-governance group, never to report consumers, and keep it out of Power BI semantic models.
# MAGIC - Usage data comes from audit system tables. Only aggregates are persisted (counts, last read time), not user
# MAGIC   identities or statement text. Keep it that way: workforce identities are PII under the client's policies.
# MAGIC - The notebook only reads metadata; it never queries the views themselves, so no patient data is scanned.
# MAGIC
# MAGIC **Re-running**: the notebook is idempotent. Both tables are overwritten on each run (`analyzed_at` records when).

# COMMAND ----------

# MAGIC %pip install sqlglot==30.23.0 --quiet

# COMMAND ----------

# sqlglot is pinned above on purpose: classification results (and fingerprints) depend on its
# parser and SQL generator. Bump it deliberately and re-run the unit tests when upgrading.
# Keep the %pip cell free of plain Python comments, or Databricks will not treat it as a magic cell.
dbutils.library.restartPython()

# COMMAND ----------

# Parameters (notebook widgets, also settable as job task parameters).
dbutils.widgets.text("catalogs", "", "Catalogs to analyze (comma-separated, empty = all)")
dbutils.widgets.text("output_catalog", "main", "Output catalog")
dbutils.widgets.text("output_schema", "platinum_inventory", "Output schema")
dbutils.widgets.text("lookback_days", "90", "Usage lookback window (days)")

catalogs = [c.strip().lower() for c in dbutils.widgets.get("catalogs").split(",") if c.strip()]
output_catalog = dbutils.widgets.get("output_catalog")
output_schema = dbutils.widgets.get("output_schema")
lookback_days = int(dbutils.widgets.get("lookback_days"))
# Backtick-quoted to tolerate names with special characters.
target = f"`{output_catalog}`.`{output_schema}`"

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {target}")

# COMMAND ----------

# MAGIC %md ## 1. View definitions

# COMMAND ----------

from pyspark.sql import functions as F

# information_schema.views holds the SQL body; information_schema.tables adds owner,
# comment and timestamps. System/internal catalogs and information_schema are excluded.
views_df = (
    spark.table("system.information_schema.views").alias("v")
    .join(
        spark.table("system.information_schema.tables").alias("t"),
        on=[F.col("v.table_catalog") == F.col("t.table_catalog"),
            F.col("v.table_schema") == F.col("t.table_schema"),
            F.col("v.table_name") == F.col("t.table_name")],
        how="left",
    )
    .where(~F.col("v.table_catalog").isin("system", "__databricks_internal"))
    .where(F.col("v.table_schema") != "information_schema")
    .select(
        # Lower-cased three-part name: the join key used throughout this notebook.
        F.lower(F.concat_ws(".", "v.table_catalog", "v.table_schema", "v.table_name")).alias("view_full_name"),
        F.col("v.table_catalog").alias("catalog"),
        F.col("v.table_schema").alias("schema"),
        F.col("v.table_name").alias("view_name"),
        F.col("v.view_definition"),
        F.col("t.table_owner").alias("owner"),
        F.col("t.comment"),
        F.col("t.created"),
        F.col("t.last_altered"),
    )
)
if catalogs:
    views_df = views_df.where(F.lower("catalog").isin(catalogs))

# Hundreds to a few thousand rows: classification runs on the driver (no UDF needed).
# If the estate grows to tens of thousands of views, move classify_view into a pandas UDF.
views_rows = views_df.select("view_full_name", "catalog", "schema", "view_definition").collect()
print(f"Views found: {len(views_rows)}")

# COMMAND ----------

# MAGIC %md ## 2. Static classification (sqlglot)

# COMMAND ----------

from pyspark.sql import types as T
from view_classifier import classify_view

# Must stay aligned with view_classifier.ViewProfile (plus view_full_name and source_views,
# which are added below). Rows are built positionally from these field names.
PROFILE_SCHEMA = T.StructType([
    T.StructField("view_full_name", T.StringType()),
    T.StructField("category", T.StringType()),
    T.StructField("source_tables", T.ArrayType(T.StringType())),
    T.StructField("source_views", T.ArrayType(T.StringType())),
    T.StructField("logic_features", T.ArrayType(T.StringType())),
    T.StructField("has_filter", T.BooleanType()),
    T.StructField("filter_sql", T.StringType()),
    T.StructField("projected_columns", T.IntegerType()),
    T.StructField("computed_columns", T.ArrayType(T.StringType())),
    T.StructField("renamed_columns", T.IntegerType()),
    T.StructField("select_star", T.BooleanType()),
    T.StructField("fingerprint", T.StringType()),
    T.StructField("error", T.StringType()),
])

view_names = {r.view_full_name for r in views_rows}
profiles = []
for r in views_rows:
    # Each view is qualified against its own catalog/schema so bare table names resolve correctly.
    p = classify_view(r.view_definition, default_catalog=r.catalog, default_schema=r.schema).to_dict()
    # Views that read from other views: view chains are a typical symptom of the "swamp".
    p["source_views"] = [s for s in p["source_tables"] if s in view_names]
    p["view_full_name"] = r.view_full_name
    profiles.append(p)

profiles_df = spark.createDataFrame([tuple(p[f.name] for f in PROFILE_SCHEMA.fields) for p in profiles],
                                    schema=PROFILE_SCHEMA)
display(profiles_df.groupBy("category").count().orderBy(F.desc("count")))

# COMMAND ----------

# MAGIC %md ## 3. Actual usage (lineage + query history)
# MAGIC
# MAGIC `table_lineage` records view reads from notebooks, jobs, DBSQL and connectors.
# MAGIC To attribute reads to Power BI it is joined with `system.query.history` on `statement_id`,
# MAGIC when that column exists in your workspace. If it does not, total usage is reported without attribution.
# MAGIC In Import mode, Power BI reads usually appear under the refresh identity (user or service principal),
# MAGIC so `distinct_principals` underestimates the number of end users.

# COMMAND ----------

# Lineage events in the lookback window whose source is one of the inventoried views.
lineage = (
    spark.table("system.access.table_lineage")
    .where(F.col("event_date") >= F.date_sub(F.current_date(), lookback_days))
    .where(F.col("source_table_full_name").isNotNull())
    .withColumn("view_full_name", F.lower("source_table_full_name"))
    .join(views_df.select("view_full_name"), "view_full_name", "left_semi")
)

# Only aggregates are kept: created_by (a workforce identity, i.e. PII) is reduced to a count.
usage = lineage.groupBy("view_full_name").agg(
    F.count("*").alias("reads"),
    F.countDistinct("created_by").alias("distinct_principals"),
    F.max("event_time").alias("last_read"),
    F.collect_set("entity_type").alias("entity_types"),
)

if "statement_id" in lineage.columns:
    # Statements issued by Power BI (client_application contains "Power BI" / "PowerBI").
    # Only statement_id is selected: statement_text may contain PHI literals and is never read.
    powerbi_statements = (
        spark.table("system.query.history")
        .where(F.col("start_time") >= F.date_sub(F.current_date(), lookback_days))
        .where(F.lower(F.coalesce("client_application", F.lit(""))).rlike("power ?bi"))
        .select("statement_id")
        .distinct()
    )
    powerbi_usage = (
        lineage.join(powerbi_statements, "statement_id")
        .groupBy("view_full_name")
        .agg(F.count("*").alias("powerbi_reads"), F.max("event_time").alias("powerbi_last_read"))
    )
    usage = usage.join(powerbi_usage, "view_full_name", "left")
else:
    print("table_lineage does not expose statement_id: skipping Power BI attribution.")
    # Keep the output schema stable so downstream queries work either way.
    usage = (usage.withColumn("powerbi_reads", F.lit(None).cast("long"))
                  .withColumn("powerbi_last_read", F.lit(None).cast("timestamp")))

# COMMAND ----------

# MAGIC %md ## 4. Final inventory

# COMMAND ----------

from pyspark.sql import Window

inventory = (
    views_df.join(profiles_df, "view_full_name", "left")
    .join(usage, "view_full_name", "left")
    .withColumn("reads", F.coalesce("reads", F.lit(0)))
    .withColumn("powerbi_reads", F.coalesce("powerbi_reads", F.lit(0)))
    # No reads in the lookback window: first candidates for deprecation.
    .withColumn("unused", F.col("reads") == 0)
    .withColumn("reads_from_view", F.size("source_views") > 0)
    # Exact duplicates: same normalized definition (qualified tables; formatting and casing ignored).
    .withColumn("duplicate_group_size",
                F.when(F.col("fingerprint").isNotNull(),
                       F.count("*").over(Window.partitionBy("fingerprint"))).otherwise(F.lit(0)))
    .withColumn("analyzed_at", F.current_timestamp())
)

# Full overwrite on every run; overwriteSchema allows the schema to evolve with the classifier.
(inventory.write.mode("overwrite").option("overwriteSchema", "true")
    .saveAsTable(f"{target}.view_inventory"))

# COMMAND ----------

# MAGIC %md ## 5. Redundancy

# COMMAND ----------

inv = spark.table(f"{target}.view_inventory")

# Group 1: views whose normalized definitions are identical (safe to consolidate into one).
duplicates = (
    inv.where("duplicate_group_size > 1")
    .groupBy("fingerprint")
    .agg(F.lit("DUPLICATE_DEFINITION").alias("kind"),
         F.first("source_tables").alias("source_tables"),
         F.collect_list("view_full_name").alias("views"),
         F.sum("reads").alias("total_reads"))
)

# Group 2: source tables with more than one FILTER_ONLY view on top. Each group is a
# candidate to collapse into a single certified table + Power BI RLS / perspectives.
filter_only_by_source = (
    inv.where("category = 'FILTER_ONLY'")
    .withColumn("source_table", F.element_at("source_tables", 1))  # FILTER_ONLY has exactly 1 source
    .groupBy("source_table")
    .agg(F.lit("FILTER_ONLY_BY_SOURCE").alias("kind"),
         F.collect_list("view_full_name").alias("views"),
         F.collect_list("filter_sql").alias("filters"),
         F.sum("reads").alias("total_reads"))
    .where(F.size("views") > 1)
)

# Columns absent from one side (fingerprint / source_table / filters) are filled with NULL.
redundancy = duplicates.unionByName(filter_only_by_source, allowMissingColumns=True)
redundancy.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{target}.view_redundancy")

# COMMAND ----------

# MAGIC %md ## 6. Summary

# COMMAND ----------

# One row per category: how many views, and how many are unused / used by Power BI /
# chained on other views / duplicated.
display(spark.sql(f"""
  SELECT category,
         count(*)                                                  AS views,
         sum(CASE WHEN unused THEN 1 ELSE 0 END)                   AS unused_views,
         sum(CASE WHEN powerbi_reads > 0 THEN 1 ELSE 0 END)        AS used_by_powerbi,
         sum(CASE WHEN reads_from_view THEN 1 ELSE 0 END)          AS reads_from_another_view,
         sum(CASE WHEN duplicate_group_size > 1 THEN 1 ELSE 0 END) AS duplicated
  FROM {target}.view_inventory
  GROUP BY category
  ORDER BY views DESC
"""))

# COMMAND ----------

# Base tables with the most filter-only views on top: candidates to replace with RLS / perspectives in Power BI.
display(spark.sql(f"""
  SELECT source_table, size(views) AS filter_views, total_reads, filters
  FROM {target}.view_redundancy
  WHERE kind = 'FILTER_ONLY_BY_SOURCE'
  ORDER BY filter_views DESC
"""))

# COMMAND ----------

# Views that sqlglot could not parse: review manually.
# Note: this shows the raw view_definition; run it only as a member of the platform/governance group.
display(spark.sql(f"""
  SELECT view_full_name, error, view_definition
  FROM {target}.view_inventory WHERE category = 'PARSE_ERROR'
"""))
