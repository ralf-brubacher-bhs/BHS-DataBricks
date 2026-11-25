# Security for Power BI on Databricks: RLS, OLS and PII/PHI masking

Nov 25, 2026 · @Ralf

## Summary

**The single rule that decides everything: Unity Catalog (UC) security is evaluated against the identity that sends the SQL to Databricks, not against the person looking at the report.** If that identity is the end user (DirectQuery with Entra ID SSO), UC row filters, column masks and GRANTs protect the report. If that identity is a fixed account (any Import refresh, or DirectQuery with stored credentials), UC sees one user only, and per-user security must be rebuilt in the Power BI semantic model with RLS and OLS.

Recommendation for the platinum layer:

1. **Enforce PII/PHI protection in UC, always.** Use ABAC column-mask policies on governed tags, with the Power BI refresh service principal deliberately *not* exempt, so sensitive values never land in an Import model in clear text unless a model is explicitly approved for them.
2. **Enforce audience filtering (who sees which rows) in the layer that sees the real user.** DirectQuery + SSO: UC row filters. Import: Power BI dynamic RLS driven by a security bridge table that is published from UC, so both layers read one source of truth for entitlements.
3. **Use GRANTs and OLS for object visibility,** never perspectives or hidden columns.
4. **Keep end users as workspace Viewers** (or app audience). RLS and OLS do not apply to Admin, Member or Contributor roles.

Feature status checked on 2026-11-25 against official documentation: UC table-level row filters and column masks and ABAC row-filter and column-mask policies on tables are generally available. ABAC on views, metastore-level policies, identity attributes and context attributes in policies are Beta. Power BI OLS can now be authored in Power BI Desktop TMDL view or in Tabular Editor.

## 1. Identity flow: who Databricks thinks is querying

Every Power BI query to Databricks arrives as exactly one Databricks principal. `current_user()`, `session_user()` and `is_account_group_member()` in a row filter, column mask or dynamic view resolve to that principal.

| Power BI setup | Identity Databricks sees | UC row filters / masks act per end user? | Where per-user security must live |
| --- | --- | --- | --- |
| DirectQuery, cloud connection, SSO enabled ("Report viewers can only access this data source with their own Power BI identities using DirectQuery") | Each report viewer's Entra ID identity | Yes | UC (Power BI RLS optional, as a second layer) |
| DirectQuery through on-premises or VNet gateway with "Use SSO via Microsoft Entra ID for DirectQuery queries" | Each report viewer's Entra ID identity | Yes | UC |
| DirectQuery, SSO off (OAuth of the publisher, PAT, Databricks client credentials, Entra service principal) | One fixed identity | No, everyone gets that identity's view | Power BI RLS/OLS |
| Import (any credential) | The refresh credential, once per refresh | No, data is materialized as that identity saw it | Power BI RLS/OLS |
| Dual / composite tables | Import part: refresh identity. DirectQuery part: viewer (SSO) or fixed | Only for the DirectQuery part, and only with SSO | Both, kept consistent |
| Power BI Desktop (authoring) | The author's own credential | Yes, for the author only | n/a |

Key facts and requirements:

- **SSO is DirectQuery only.** Microsoft Entra SSO, through the cloud or a gateway, never applies to Import refresh. Kerberos "DirectQuery and Import" SSO exists only for on-premises Kerberos sources, not Databricks ([gateway SSO overview](https://learn.microsoft.com/power-bi/connect-data/service-gateway-sso-overview)).
- **The viewer must exist in Databricks.** With SSO, the Entra user must be provisioned to the Databricks account (SCIM or automatic identity management), assigned to the workspace, granted `USE CATALOG`, `USE SCHEMA` and `SELECT`, and `CAN USE` on the SQL warehouse. Otherwise the visual fails with a permission error.
- **Same tenant.** The semantic model and the Azure Databricks workspace must be in the same Entra tenant for SSO. Publishing from Databricks only targets workspaces in the user's home tenant ([Publish to Power BI service](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi/service)).
- **Refresh credentials.** Prefer a Databricks-managed service principal with M2M OAuth ("Databricks Client Credentials"). An Entra-managed service principal has a one-hour token limit with the Power BI connector, so long refreshes fail; a Databricks-managed one refreshes its token automatically ([M2M for Power BI](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi/m2m)). Avoid PATs and avoid a person's OAuth token (it breaks when the person leaves, and it imports that person's view of masked data).
- **Gateways.** A cloud connection is enough for public Databricks endpoints. Use a VNet or on-premises data gateway when the workspace uses Private Link or the storage firewall blocks CloudFetch. Databricks client credentials on an on-premises gateway need gateway v3000.270.10 or later. Gateway Entra SSO for DirectQuery supports Azure Databricks, but the tenant admin must enable "Microsoft Entra Single Sign-On (SSO) for Gateway".
- **Publish to Power BI from Catalog Explorer** creates the semantic model in DirectQuery or Import, with OAuth or PAT. It needs Premium, PPU or Fabric capacity, XMLA read-write, and admin consent for the "Databricks Dataset Publishing Integration" app. After publishing, switch the data source credentials to SSO (DirectQuery) or to the refresh service principal (Import). The tool copies tables, column comments and FK relationships; it does **not** create RLS or OLS roles.
- **Role switching.** If a user has Assume permission on a Databricks role, the OAuth connection can be authorized as that role and Power BI then runs every query as the role ([Power BI with Azure Databricks](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi)). Treat this as a fixed identity for security design.

> **Diagram:** identity paths · 3 Power BI paths into Unity Catalog. The interactive diagram is only available in the [online version](https://claude.ai/artifact/1ub1HFxNWj3oEseMwRGAAW).

Only the top path lets UC tell viewers apart. In the other two, UC still protects the data from the service account's point of view, which is exactly why PII masks belong there.

## 2. Databricks Unity Catalog controls

UC offers four mechanisms that combine; Databricks recommends ABAC policies as the default for row filters and column masks at scale ([Control access to sensitive data](https://learn.microsoft.com/azure/databricks/getting-started/starter-journey/data-access-control/)).

| Mechanism | Security type | Scope | Status (2026-11-25) | Use in the platinum layer |
| --- | --- | --- | --- | --- |
| [Privileges (GRANT/REVOKE)](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/manage-privileges/) | Object-level (catalog, schema, table, view, function) | Any object | GA | OLS equivalent: who may see a table or certified view at all |
| [ABAC row filter and column mask policies](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/) | Row and column value level | Every table under a catalog/schema matching governed tags | GA on tables, MVs and streaming tables; Beta on views and at metastore level | Default for PII/PHI masks and for broad row filters |
| [Table-level row filters and column masks](https://learn.microsoft.com/azure/databricks/tables/row-and-column-filters) | Row and column value level | One table | GA | Exceptions with table-specific logic |
| [Dynamic views](https://learn.microsoft.com/azure/databricks/views/dynamic) | Row, column, masking inside a view | One view | GA | Curated or joined outputs for a group that has no access to base tables |

### 2.1 GRANTs as object-level security

Grant to **account groups**, never to individuals, and grant on the certified objects only. A user needs `USE CATALOG` + `USE SCHEMA` + `SELECT`; policies never grant access on their own.

```sql
-- Certified consumption schema: Power BI readers see only this
GRANT USE CATALOG ON CATALOG platinum TO `pbi_readers`;
GRANT USE SCHEMA  ON SCHEMA  platinum.certified TO `pbi_readers`;
GRANT SELECT      ON SCHEMA  platinum.certified TO `pbi_readers`;

-- Refresh identity for Import models (Databricks-managed service principal)
GRANT USE CATALOG ON CATALOG platinum TO `sp-pbi-refresh`;
GRANT USE SCHEMA, SELECT ON SCHEMA platinum.certified TO `sp-pbi-refresh`;
-- plus CAN USE on the SQL warehouse (workspace permission, not a UC grant)
```

Column-level GRANTs do not exist in UC. Hide a column with a mask, a view that omits it, or Power BI OLS.

### 2.2 ABAC policies (recommended)

Governed tags are defined at account level; data stewards tag columns (or let automatic data classification tag them); a policy attached at catalog or schema level applies to every matching table, including future ones. Requirements: serverless or SQL warehouse, or standard/dedicated compute on DBR 16.4+ ([requirements](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/requirements)). Power BI always queries through a SQL warehouse, so this is satisfied.

```sql
-- 1) Masking UDFs (deterministic, simple, error-safe)
CREATE FUNCTION gov.sec.mask_redact(v STRING) RETURNS STRING
  DETERMINISTIC RETURN '***';

CREATE FUNCTION gov.sec.mask_email(v STRING) RETURNS STRING
  DETERMINISTIC RETURN CONCAT('***@', SUBSTRING_INDEX(v, '@', -1));

-- 2) Column mask policy driven by governed tags
CREATE POLICY mask_pii_email
ON CATALOG platinum
COLUMN MASK gov.sec.mask_email
TO `account users` EXCEPT `pii_readers`
FOR TABLES
MATCH COLUMNS has_tag_value('pii', 'email') AS c
ON COLUMN c;

-- 3) Row filter policy: EMEA analysts only see EMEA rows
CREATE FUNCTION gov.sec.f_region(region STRING, allowed STRING) RETURNS BOOLEAN
  DETERMINISTIC RETURN array_contains(split(allowed, ','), lower(region));

CREATE POLICY rf_emea
ON SCHEMA platinum.certified
ROW FILTER gov.sec.f_region
TO `emea_analysts`
FOR TABLES
MATCH COLUMNS has_tag('region') AS rgn
USING COLUMNS (rgn, 'emea');
```

Rules that bite:

- **One distinct row filter and one distinct mask per column can resolve per user.** If two different policies match the same user and column, the query fails. Design policies so audiences do not overlap, or make them resolve to the same UDF and arguments.
- **Exemptions see clear data.** Put only ETL and pipeline identities in `EXCEPT`. A pipeline identity that is *not* exempt bakes masked values permanently into materialized views and streaming tables it refreshes.
- **Quotas:** 100 policies per catalog or schema, 50 per table, 20 principals per `TO`/`EXCEPT`.
- **Beta features to avoid for PHI:** ABAC on views (DBR 19+), metastore-level policies, identity attributes (`has_identity_attribute_value`) and context attributes. Azure Databricks does not support preview features for PHI except those listed in its HIPAA regional table ([HIPAA](https://learn.microsoft.com/azure/databricks/security/privacy/hipaa)).

### 2.3 Table-level row filters and column masks

Same UDF model, bound with `ALTER TABLE`. The table owner can change them, which is why ABAC is preferred for governance.

```sql
CREATE FUNCTION gov.sec.f_sales_rls(region STRING) RETURNS BOOLEAN
RETURN is_account_group_member('sales_admin')
    OR EXISTS (SELECT 1 FROM gov.sec.user_region m
               WHERE m.principal = session_user() AND m.region = region);

ALTER TABLE platinum.certified.fact_sales SET ROW FILTER gov.sec.f_sales_rls ON (region);
ALTER TABLE platinum.certified.dim_patient ALTER COLUMN ssn SET MASK gov.sec.mask_redact;
```

Limitations to plan for ([docs](https://learn.microsoft.com/azure/databricks/tables/row-and-column-filters)): cannot be set on a view; no time travel (ABAC time travel is Beta); no deep/shallow clone; a filter cannot read a table that itself has a filter or mask (exempt the function owner in ABAC); not visible through Iceberg REST or path-based access; AI Search indexes cannot be built from them; Fabric mirroring skips tables with RLS/CLM. Enable ANSI mode so a type mismatch in a UDF errors instead of silently returning all rows.

### 2.4 Dynamic views

```sql
CREATE VIEW platinum.certified.v_customer AS
SELECT customer_id,
       CASE WHEN is_account_group_member('pii_readers') THEN email
            ELSE regexp_extract(email, '^.*@(.*)$', 1) END AS email,
       country, segment
FROM platinum.core.dim_customer
WHERE is_account_group_member('global_readers') OR country IN ('AR','CL','UY');
```

Use `is_account_group_member()` (account groups), not `is_member()` (workspace groups). Dynamic views optimize better than row filters, but they carry no tags or policy metadata for audit and have no secure-view barrier, so a crafted predicate can probe filtered rows ([ABAC vs RLS/CM](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/abac-vs-rls-cm)). For PII/PHI prefer ABAC masks on the base table; use dynamic views for shaping, not as the only control. This also fits the earlier plan: few certified views, not hundreds of filtered ones.

## 3. Power BI semantic model controls

Power BI RLS and OLS are defined as **roles** in the semantic model and enforced by the Analysis Services engine for every query from a report, Analyze in Excel, XMLA client or Copilot, in Import, DirectQuery, Dual and Direct Lake alike ([RLS](https://learn.microsoft.com/fabric/security/service-admin-row-level-security), [OLS](https://learn.microsoft.com/fabric/security/service-admin-object-level-security)).

### 3.1 Row-level security

**Static RLS** hard-codes a value per role (`[Region] = "West"`). It does not scale past a handful of audiences.

**Dynamic RLS** is the standard: one role, filtered by the signed-in UPN through a security bridge table.

```dax
// Role "Users", table filter on SecurityUserScope
'SecurityUserScope'[UPN] = USERPRINCIPALNAME()
```

Model pattern:

1. `SecurityUserScope` (UPN, ScopeKey) is published from UC as a certified table, sourced from HR or the entitlement system. One row per user and allowed scope.
2. `DimScope` (ScopeKey, Region, BusinessUnit, ...) or the real dimension sits between the bridge and the facts.
3. Relationship bridge → dimension is many-to-one; enable **Apply security filter in both directions** only on that one relationship if the filter must flow from the bridge into the dimension. Otherwise filter the dimension with `CONTAINS`/`TREATAS` logic in the role expression.
4. Hide the bridge table (hiding is cosmetic; OLS it away for Viewers if its contents are sensitive).

Alternative without bidirectional filtering:

```dax
// Role filter on DimRegion
[RegionKey] IN
    CALCULATETABLE (
        VALUES ( 'SecurityUserScope'[RegionKey] ),
        'SecurityUserScope'[UPN] = USERPRINCIPALNAME ()
    )
```

Facts to remember:

- **RLS applies only to Viewers** (and app audiences, and users with only Build or Read permission). Workspace Admin, Member and Contributor bypass RLS and OLS.
- **Roles are additive.** A user in two roles sees the union. A user who has access to the model but no role sees nothing.
- **Members**: users, Entra security groups, mail-enabled and distribution groups. Microsoft 365 groups and service principals cannot be role members.
- **B2B guests**: `USERPRINCIPALNAME()` may return `user@partner.com` or `user_partner.com#EXT#@tenant.onmicrosoft.com`. Store exactly what the function returns, and add guests directly rather than through groups.
- **`USERELATIONSHIP()` under RLS** can raise errors; avoid it in measures of secured models.
- **Embedding (app owns data)**: pass `EffectiveIdentity` (username, roles, optional `CUSTOMDATA()`) in the embed token. There is no token passthrough to Databricks in this pattern, so Databricks sees the embedding service principal only.

### 3.2 Object-level security

OLS hides whole tables or columns, including their metadata. A visual that uses a secured object fails for that user as if the field did not exist, so build separate reports per audience instead of one report that half-breaks.

Authoring options: **TMDL view in Power BI Desktop** (no external tool needed) or **Tabular Editor** over the External Tools ribbon or the XMLA endpoint.

```tmdl
createOrReplace

    role 'Analyst - no PHI'
        modelPermission: read

        tablePermission Patient
            columnPermission SSN
                metadataPermission: none
            columnPermission DateOfBirth
                metadataPermission: none

        tablePermission ClinicalNotes
            metadataPermission: none
```

OLS restrictions: applies only to Viewers; *RLS and OLS cannot be combined from different roles for the same user (if one role a user belongs to has RLS and another has OLS, queries return* an error); measures that reference a secured column are also blocked; Quick insights, Smart narrative and Excel Data Types are unsupported on OLS models ([OLS restrictions](https://learn.microsoft.com/analysis-services/tabular-models/object-level-security#restrictions)). Define RLS and OLS in the same role when one audience needs both.

### 3.3 What is not security

| Feature | Why it is not a control |
| --- | --- |
| Perspectives | A navigation subset; every object stays queryable through DAX, Excel or XMLA |
| Hidden tables or columns | Hidden only in the field list; still queryable |
| Report or page filters, slicers | Removable by anyone who can edit, export or use Analyze in Excel |
| Separate reports per audience on one model | Reports do not restrict the model; Build permission exposes all of it |
| Workspace roles | Grant Edit, which disables RLS/OLS for that person |

### 3.4 Permissions around the model

- Give consumers **Viewer** in the workspace or, better, access through an **org app** audience.
- Grant **Build** only to people who may create their own reports; RLS and OLS still apply to them.
- Restrict **Export** (tenant setting and sensitivity labels); apply Microsoft Purview **sensitivity labels** such as "Highly Confidential - PHI" to the model, which flow to exports.
- Certify (endorse) the semantic model so self-service users build on the governed one instead of new copies.

## 4. Scenario matrix by storage mode

Pick the row that matches the model, then implement every column; "UC" means the control is enforced in Databricks, "PBI" in the semantic model.

| # | Scenario | Row security | Column / object security | PII/PHI masking | Main risk | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| A | DirectQuery + Entra SSO (cloud connection) | UC row filters / ABAC per viewer. Optional PBI RLS as UX layer | UC GRANTs; PBI OLS to hide fields from the model | UC masks per viewer | Every viewer must be provisioned in Databricks with SELECT and warehouse access; "Test as role" does not work | **Best fidelity.** Use for PHI detail and operational reporting |
| B | DirectQuery + Entra SSO via VNet / on-prem gateway (Private Link) | Same as A | Same as A | Same as A | Gateway admin must enable Entra SSO for gateway; gateway sizing | Same as A when the workspace is private |
| C | DirectQuery, fixed credential (SP, PAT, publisher OAuth) | **PBI dynamic RLS** (UC sees one principal) | PBI OLS + UC GRANTs scoped to that principal | UC masks evaluated for the SP: decide per model what it may see in clear | One SP sees the union of all audiences; a missing role leaks nothing (no role = no data) but a wrong role leaks a lot | Acceptable; prefer A when per-user audit in Databricks matters |
| D | Import, refresh by service principal | **PBI dynamic RLS** | PBI OLS; UC GRANTs restrict what can be imported at all | UC masks applied at refresh: masked values are stored masked; clear values only if the SP is exempt | Data copied into the model leaves UC governance; anyone with Edit or a PBIX download sees everything | **Default for aggregated dashboards.** Keep PII masked or excluded at source |
| E | Import, refresh with a person's OAuth | PBI RLS | PBI OLS | Model holds what that person could see | Breaks when the person leaves; may import data the audience must not see | Avoid |
| F | Composite: Import/Dual dims + DirectQuery facts with SSO | PBI RLS (covers Import part) **and** UC row filters (DirectQuery part) with the same entitlements | PBI OLS across the model | UC masks on both; Import side frozen as refresh SP | Two engines must agree; Dual tables answer from cache or source depending on the query, so security must be identical in both | Use only when needed for performance; source both from one entitlement table |
| G | Composite: DirectQuery to another Power BI semantic model (chained) | RLS of the remote model applies with the viewer's identity; local RLS cannot override it | OLS of the remote model applies | Inherited | Build permission required on the source model | Good for self-service on a certified model |
| H | Direct Lake over a Fabric mirrored Azure Databricks catalog | PBI RLS (or OneLake security) | PBI OLS | **Not inherited.** Tables with UC RLS/CLM are not mirrored at all; UC grants are not carried over | Silent governance gap if tags/masks are assumed to travel | Only for non-sensitive data, or materialize de-identified copies first |
| I | Embedded, app owns data | PBI RLS through `EffectiveIdentity` / `CUSTOMDATA()` | PBI OLS via roles in the token | UC masks for the embedding SP | No SSO to Databricks in this pattern | Use for external portals |
| J | Paginated reports on DirectQuery SSO | UC per viewer | UC | UC | "Test as role" unsupported; validate with real users | Fine for row-level PHI listings |

Notes on the matrix:

- **A vs D is the real decision.** A gives per-user enforcement and per-user audit in `system.access.audit` and `system.query.history`, at the cost of warehouse load and latency per visual. D gives speed and lower cost, at the cost of re-implementing audience filters in the model.
- **Dual mode with SSO.** A Dual table can be answered from the import cache; at that moment UC is not consulted. Treat any Dual table as Import for security purposes.
- **Calculated tables/columns referencing an SSO DirectQuery table** work in the service only with a shareable cloud connection or granular access control ([DirectQuery limitations](https://learn.microsoft.com/power-bi/connect-data/desktop-use-directquery#considerations-and-limitations)).
- **Fabric mirroring** uses the connection credential for all queries and does not carry UC permissions; tables with RLS/CLM policies, views and Delta Sharing tables are unsupported ([mirroring security](https://learn.microsoft.com/fabric/mirroring/azure-databricks-security), [limitations](https://learn.microsoft.com/fabric/mirroring/azure-databricks-limitations)). Trusted workspace access to ADLS bypasses UC policies entirely, since they are not enforced at storage level.
- **UC metric views published to Power BI** are Private Preview ([Power BI with Azure Databricks](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi)); do not design security around them yet.

## 5. PII and PHI masking patterns

Mask in UC, at query time, by governed tag; never rely on Power BI to hide a sensitive value, because any Import model holds whatever the refresh identity could read.

### 5.1 Technique catalogue

| Technique | Example output | Joinable / countable? | Reversible? | Good for | UDF sketch |
| --- | --- | --- | --- | --- | --- |
| Nullify | `NULL` | No | No | Free text, clinical notes, SSN for most users | `RETURN CAST(NULL AS STRING)` |
| Redact constant | `***` | No | No | Names, addresses | `RETURN '***'` |
| Partial reveal | `***-**-6789`, `***@contoso.com` | No | No | Support and call-centre lookups | `CONCAT('***-**-', RIGHT(v, 4))` |
| Deterministic hash (salted, versioned) | `9f86d0...` | Yes, consistent across tables | No (if salt is secret) | Distinct counts and joins of patients/customers without identity | `SHA2(CONCAT(v, salt, ver), 256)` |
| Tokenization (vault) | `TKN-000184` | Yes | Yes, only via the token vault | Re-identification by an authorized service | Lookup to a restricted mapping table or external vault |
| Generalization | DOB → year; ZIP → first 3 digits; age → band | Partially | No | Analytics under HIPAA Safe Harbor style rules | `YEAR(dob)`, `LEFT(zip, 3)` |
| Date shifting | date + patient-specific offset | Intervals preserved | Only with offset table | Longitudinal clinical analytics | `date_add(d, offset)` from a protected table |
| Numeric rounding / bucketing | salary → nearest 1,000 | Aggregates approximate | No | Compensation, small cell counts | `ROUND(v / 1000) * 1000` |
| Suppression of rows | row removed | n/a | No | Small cohorts (n < 11 style rules), VIP records | Row filter policy |

Hashing a low-entropy value (SSN, phone, DOB) without a secret salt is reversible by brute force; keep the salt in a function owned by a governance principal, or use HMAC with a secret key, and rotate by version as in the Databricks consistent-hashing pattern ([common patterns](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/common-patterns)).

### 5.2 Tiered access by group (one policy per column type)

```sql
-- Tier the reveal by group inside one UDF so only one mask resolves per user
CREATE FUNCTION gov.sec.mask_ssn(v STRING) RETURNS STRING
DETERMINISTIC
RETURN CASE
  WHEN is_account_group_member('phi_full')    THEN v
  WHEN is_account_group_member('phi_partial') THEN CONCAT('***-**-', RIGHT(v, 4))
  ELSE NULL
END;

CREATE POLICY mask_ssn ON CATALOG platinum
COLUMN MASK gov.sec.mask_ssn
TO `account users` EXCEPT `sp-etl`
FOR TABLES
MATCH COLUMNS has_tag_value('phi', 'ssn') AS c ON COLUMN c;

-- Pseudonymous key for analytics
CREATE FUNCTION gov.sec.pseudo_id(v STRING) RETURNS STRING
DETERMINISTIC
RETURN CASE WHEN is_account_group_member('phi_full') THEN v
            ELSE sha2(concat(v, gov.sec.secret_salt(), '|v1'), 256) END;
```

`gov.sec.secret_salt()` is a SQL function whose body returns the salt and on which only the policy owner has `EXECUTE`; users never call it directly because UC evaluates masks with the function owner's rights. Note that `is_account_group_member()` inside a mask is evaluated for the querying identity, so in Import mode it is evaluated for the refresh SP.

### 5.3 Suggested tag taxonomy

| Governed tag | Values | Default policy |
| --- | --- | --- |
| `pii` | `name`, `email`, `phone`, `address`, `national_id`, `dob` | Redact or partial for `account users`, clear for `pii_readers` |
| `phi` | `mrn`, `ssn`, `diagnosis`, `procedure`, `note`, `service_date` | Null by default; partial/pseudonymous for `phi_partial`; clear for `phi_full` |
| `classification` | `unverified`, `internal`, `confidential`, `restricted` | Block tables still `unverified` with a `FALSE` row filter until stewards classify them |
| `region` / `business_unit` | column marker | Row filter policies by audience |

Use Databricks automatic data classification to propose tags and keep a steward in the loop; governed tags take a few minutes to take effect after assignment.

### 5.4 HIPAA considerations

- **De-identification standard.** HIPAA recognizes two methods: Safe Harbor (remove 18 identifier types, including names, geographic units smaller than a state except the first three ZIP digits under population rules, all date elements except year, phone, email, SSN, MRN, account numbers, device IDs, IP, biometrics, full-face photos, any other unique code) or Expert Determination ([HHS de-identification guidance](https://www.hhs.gov/sites/default/files/ocr/privacy/hipaa/understanding/coveredentities/De-identification/hhs_deid_guidance.pdf)). Masked data that keeps a re-identifying hash, exact dates or a full ZIP is still PHI.
- **Minimum necessary.** Default every PHI column to null or pseudonymous and open it per role. In Power BI, give PHI detail only through DirectQuery SSO models (scenario A) so each access is attributable to a person.
- **Platform.** Every Databricks workspace that processes PHI must have the compliance security profile with HIPAA enabled; preview and Beta features are not supported for PHI unless listed ([HIPAA](https://learn.microsoft.com/azure/databricks/security/privacy/hipaa), [compliance security profile](https://learn.microsoft.com/azure/databricks/security/privacy/security-profile)). Microsoft's BAA must cover Azure and Power BI/Fabric in your agreement.
- **Don't leak PHI into metadata.** Workspace names, job names, tags and connection names may sit outside the compliance boundary; never put patient data in them.
- **Exports and caches.** Import models, Excel exports, subscriptions and dashboards tiles cache data. Apply sensitivity labels, restrict export, and keep PHI-bearing Import models in a dedicated, access-reviewed workspace if they must exist at all.
- **Audit retention.** Keep `system.access.audit` and Power BI activity events for the retention your compliance officer sets (HIPAA documentation retention is six years); export them to long-term storage.

## 6. Reference design for the platinum layer

One entitlement source, two enforcement points: UC masks and grants protect the data everywhere, and audience row filtering runs in UC for DirectQuery SSO and in Power BI RLS for Import, both reading the same `security` tables.

| Layer | Object | Security responsibility |
| --- | --- | --- |
| Account / Entra ID | Entra security groups synced to Databricks account groups (SCIM or automatic identity management) | Single group catalogue used by UC policies **and** Power BI role membership |
| `platinum.security` schema | `user_scope` (upn, scope\_type, scope\_key), `group_scope`, refreshed from HR/IAM | The one source of truth for "who sees which rows" |
| `platinum.core` | Conformed star dims, extension tables, facts (tables, not views) | Governed tags on PII/PHI columns; ABAC masks at catalog level; ABAC row filters by tag where DirectQuery SSO is used |
| `platinum.certified` | The few certified views, metric views | GRANT SELECT to Power BI groups and the refresh SP; no audience-specific copies |
| Power BI Import models | Star schema + `SecurityUserScope` imported from `platinum.security` | Dynamic RLS on UPN, OLS for column/table audiences, refresh SP not exempt from PII masks |
| Power BI DirectQuery SSO models | Same star, DirectQuery | UC enforces rows and masks per viewer; PBI OLS only to tidy the field list |

Implementation sequence:

1. **Inventory and classify.** Extend the step-1 view inventory with column tags: run automatic data classification, review with stewards, apply `pii`, `phi`, `classification` governed tags.
2. **Create identities.** Databricks-managed service principal `sp-pbi-refresh` per environment, with M2M OAuth secret, `CAN USE` on a dedicated BI SQL warehouse, and `SELECT` on `platinum.certified` and `platinum.security` only.
3. **Publish masking UDFs and ABAC column-mask policies** at catalog `platinum`, `TO account users EXCEPT <etl identities>`. Do not exempt `sp-pbi-refresh`; create a separate, approved `sp-pbi-refresh-phi` only for models that are allowed to hold clear PHI.
4. **Block unclassified tables** with the `classification = unverified` row-filter policy.
5. **Build `platinum.security.user_scope`** and, for DirectQuery SSO models, ABAC row-filter policies whose UDF checks `session_user()` against it (keep the table small for a broadcast join).
6. **Model in Power BI.** Import `SecurityUserScope`, create one dynamic RLS role, add OLS in the same role where needed (TMDL view or Tabular Editor), hide technical columns.
7. **Publish and wire credentials.** Import: data source credential = Databricks Client Credentials of `sp-pbi-refresh`. DirectQuery: enable SSO. Use a VNet gateway if the workspace uses Private Link.
8. **Assign audiences** through an org app or workspace Viewer role only; map Entra groups to the RLS role.
9. **Test and audit** with the matrix in section 8, then roll out domain by domain together with the view deprecation plan.
10. **Operate.** Quarterly access review of groups, role members, policy `EXCEPT` lists and SPs; alert on new tables without tags.

## 7. Performance

Security costs most in DirectQuery SSO, where every visual becomes a filtered warehouse query per viewer and results cannot be shared across users.

**Unity Catalog side** ([performance guidance](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/performance)):

- Keep UDFs simple `CASE` expressions; mark them `DETERMINISTIC`; use error-safe functions (`try_divide`) so the optimizer can push filters before masks.
- Prefer column-only predicates (constants passed through `USING COLUMNS`) to enable data skipping; when a lookup is needed, keep the entitlement table small enough for a broadcast join.
- Target principals with `TO`/`EXCEPT` instead of `is_account_group_member()` inside the UDF when possible.
- Mask only truly sensitive columns, reuse the same UDF, minimise UDF arguments (unused argument columns are still read).
- Avoid regex masks on large text; use `LEFT`/`RIGHT`/`CONCAT`.
- Prefer SQL UDFs over Python UDFs.
- Cluster facts (liquid clustering) on the row-filter column (region, business unit) so filtered scans prune files.

**Power BI side:**

- Dynamic RLS through a narrow bridge table on integer keys is cheap in Import; bidirectional security filters on large tables are not.
- In DirectQuery, every RLS predicate is added to the SQL sent to Databricks; keep role expressions simple, avoid `LOOKUPVALUE` chains, and turn on "Assume referential integrity" on relationships to get inner joins.
- Use aggregations (Import agg tables over DirectQuery detail) with RLS defined on the shared dimensions so both levels filter alike.
- Size a dedicated serverless BI warehouse for SSO concurrency; tag queries with the connector `QueryTags` option for chargeback in `system.query.history`.
- Under SSO, different viewers produce different filtered results, so result reuse across users drops compared with a fixed credential; budget warehouse capacity accordingly.

## 8. Testing and auditing

Test each audience with a real account in each storage mode, because the Power BI simulators do not cover SSO, B2B guests or service principals.

### 8.1 Test matrix

| Test | How | Expected |
| --- | --- | --- |
| UC mask per group | `SELECT` as a member of each tier on a SQL warehouse (or ask a tester); check `ssn`, `email` | Clear / partial / null as designed |
| UC row filter | Same, `SELECT region, count(*)` | Only allowed regions |
| Refresh identity view | Run the model's source query as `sp-pbi-refresh` (SQL editor "run as" is not available; use a job or `databricks` CLI with the SP's OAuth) | PII arrives masked in the Import model |
| Unclassified table | Create a new table in scope | Blocked until tagged |
| Power BI dynamic RLS | Desktop "View as" with "Other user" UPN; Service "Test as role" with a specific person | Only scoped rows |
| Power BI OLS | View as role; open a report using a secured column | Field reported as not found |
| DirectQuery SSO | Sign in as a real Viewer (Test as role is not supported for SSO) | UC result for that user; query visible under that user in `system.query.history` |
| Bypass attempts | Analyze in Excel, XMLA DAX query, export, Copilot as a Viewer with Build | Same filtered and hidden data |
| No-role user | Viewer not mapped to any role | Empty visuals, no error leakage of values |
| B2B guest | Real guest account; card visual with `USERPRINCIPALNAME()` | UPN matches bridge table |

Automate the UC side with a test notebook per release (expected counts per test group) and the Power BI side with DAX queries through the XMLA endpoint using `EffectiveUserName` / role impersonation in the connection string.

### 8.2 Databricks audit

```sql
-- Who read certified tables, through which client
SELECT event_date, user_identity.email, action_name,
       request_params.full_name_arg AS table_name,
       user_agent
FROM system.access.audit
WHERE service_name = 'unityCatalog'
  AND action_name IN ('getTable', 'generateTemporaryTableCredential')
  AND request_params.full_name_arg LIKE 'platinum.%'
  AND event_date >= current_date() - INTERVAL 30 DAYS;

-- Changes to policies, masks, filters and grants
SELECT event_time, user_identity.email, action_name, request_params
FROM system.access.audit
WHERE service_name = 'unityCatalog'
  AND (action_name ILIKE '%policy%' OR action_name ILIKE '%permission%'
       OR action_name ILIKE '%rowfilter%' OR action_name ILIKE '%columnmask%')
  AND event_date >= current_date() - INTERVAL 90 DAYS
ORDER BY event_time DESC;

-- Power BI query activity per identity (SSO shows real users)
SELECT executed_by, client_application, count(*) AS queries,
       sum(total_duration_ms)/1000 AS seconds
FROM system.query.history
WHERE client_application ILIKE '%power%bi%'
  AND start_time >= current_date() - INTERVAL 7 DAYS
GROUP BY ALL ORDER BY queries DESC;
```

Filter on `event_date` (partition column) for speed. Check the exact `action_name` and `client_application` values in your workspace with a `SELECT DISTINCT` first, because they vary by client and driver (ODBC vs ADBC). Grant `system.access` and `system.query` only to the security and platform teams.

### 8.3 Power BI audit

- **Activity log / Purview audit**: `ViewReport`, `ExportReport`, `AnalyzeInExcel`, `UpdateDatasetRls` (role membership changes), `SetScheduledRefresh`, `TakeOverDataset`, via the admin Activity Events REST API or Microsoft Purview.
- **Scanner (metadata) API**: inventory which models have RLS/OLS roles, their data sources and credentials type, and flag Import models over `platinum` without RLS.
- **Join both sides**: in fixed-credential and Import scenarios Databricks only sees the SP, so per-person accountability comes from the Power BI log; in SSO scenarios it comes from both.

## 9. Pitfalls and recommendations

| Pitfall | Consequence | Recommendation |
| --- | --- | --- |
| Assuming UC row filters protect Import models | Every viewer sees what the refresh identity saw | Re-implement audience filters as PBI dynamic RLS; keep only masks in UC for Import |
| Exempting the refresh SP from PII masks "to make it work" | Clear PII in every model, PBIX download and export | Separate approved `-phi` SP and workspace; default SP stays masked |
| Refreshing with a person's OAuth or a PAT | Breaks on leave; imports that person's privileges | Databricks-managed SP with M2M OAuth |
| Entra-managed SP for refresh | Refreshes over one hour fail | Databricks-managed SP |
| End users as workspace Members/Contributors | RLS and OLS silently bypassed | Viewers or org app audiences only |
| Perspectives or hidden columns used as security | Data fully queryable via Excel/XMLA | OLS, or don't import the column |
| Overlapping ABAC policies for one user | Query error (multiple distinct filters/masks) | Non-overlapping audiences; tiers inside one UDF |
| Pipeline identity subject to a mask | Masked values baked permanently into MVs/streaming tables | Add pipeline identities to `EXCEPT` |
| Dynamic views as the only PHI control | Probing attacks, no tag/policy audit trail | ABAC masks on base tables; views only for shape |
| `is_member()` in UC views | Ignores account groups | `is_account_group_member()` |
| UDF parameter type mismatch with ANSI off | Filter returns all rows | `spark.sql.ansi.enabled = true`; test each UDF |
| Mirroring a UC catalog into Fabric for Direct Lake | UC permissions not carried; RLS/CLM tables skipped | Treat as a new security domain; mirror only de-identified tables |
| SSO viewers not provisioned in Databricks | Visual errors on first use | Automatic identity management / SCIM, group-based grants, warehouse `CAN USE` for the group |
| UPN mismatch for guests | Guests see nothing or wrong data | Store the value `USERPRINCIPALNAME()` returns; add guests directly |
| Bidirectional security filters everywhere | Slow models, ambiguous paths | One bridge relationship or `TREATAS`-style role filters |
| PHI processed in Beta features | Outside HIPAA support | GA features only on compliance-profile workspaces |
| Hundreds of audience-specific views (today's swamp) | No single source of truth, drift | Few certified objects + policies + RLS driven by one entitlement table |

Short recommendation list:

- [ ] Tag all PII/PHI columns with governed tags and enforce ABAC masks at catalog level.
- [ ] Create Databricks-managed refresh service principals, one per environment, not exempt from masks.
- [ ] Build `platinum.security.user_scope` as the single entitlement source.
- [ ] Default new semantic models to Import + dynamic RLS + OLS; use DirectQuery SSO for PHI detail and operational drill-through.
- [ ] Restrict end users to Viewer/app access; restrict export; apply sensitivity labels.
- [ ] Automate the test matrix and schedule the audit queries with alerts.
- [ ] Confirm with the client which models are Import vs DirectQuery today (open question from the agents guide).

## Sources

All pages opened on 2026-11-25.

**Databricks (Azure Databricks docs on Microsoft Learn)**

- [Power BI with Azure Databricks](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi)
- [Publish to the Power BI service from Azure Databricks](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi/service)
- [Configure service principals on Azure Databricks for Power BI](https://learn.microsoft.com/azure/databricks/partners/bi/power-bi/m2m)
- [Row filters and column masks](https://learn.microsoft.com/azure/databricks/tables/row-and-column-filters)
- [Attribute-based access control in Unity Catalog](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/)
- [ABAC core concepts](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/core-concepts)
- [ABAC requirements, quotas and limitations](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/requirements)
- [Common patterns for row filtering and column masking](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/common-patterns)
- [When to use ABAC vs table-level row filters and column masks](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/abac-vs-rls-cm)
- [ABAC performance considerations](https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/performance)
- [Create a dynamic view](https://learn.microsoft.com/azure/databricks/views/dynamic)
- [is\_account\_group\_member function](https://learn.microsoft.com/azure/databricks/sql/language-manual/functions/is_account_group_member)
- [Control access to sensitive data](https://learn.microsoft.com/azure/databricks/getting-started/starter-journey/data-access-control/)
- [HIPAA](https://learn.microsoft.com/azure/databricks/security/privacy/hipaa) and [Compliance security profile](https://learn.microsoft.com/azure/databricks/security/privacy/security-profile)

**Microsoft Power BI and Fabric**

- [Azure Databricks connector (Power Query)](https://learn.microsoft.com/power-query/connectors/databricks-azure)
- [Row-level security (RLS) with Power BI](https://learn.microsoft.com/fabric/security/service-admin-row-level-security)
- [Object-level security (OLS)](https://learn.microsoft.com/fabric/security/service-admin-object-level-security) and [OLS restrictions](https://learn.microsoft.com/analysis-services/tabular-models/object-level-security#restrictions)
- [Overview of SSO for on-premises data gateways](https://learn.microsoft.com/power-bi/connect-data/service-gateway-sso-overview)
- [Microsoft Entra SSO for gateways](https://learn.microsoft.com/power-bi/connect-data/service-gateway-azure-active-directory-sso)
- [VNet data gateway: Entra ID SSO for DirectQuery](https://learn.microsoft.com/data-integration/vnet/use-data-gateways-sources-power-bi#microsoft-entra-id-single-sign-on-for-directquery)
- [Use DirectQuery in Power BI Desktop: limitations](https://learn.microsoft.com/power-bi/connect-data/desktop-use-directquery#considerations-and-limitations)
- [Secure Fabric mirrored databases from Azure Databricks](https://learn.microsoft.com/fabric/mirroring/azure-databricks-security)
- [Limitations of mirrored Azure Databricks in Fabric](https://learn.microsoft.com/fabric/mirroring/azure-databricks-limitations)

**Regulatory**

- [HHS: Guidance on De-identification of Protected Health Information](https://www.hhs.gov/sites/default/files/ocr/privacy/hipaa/understanding/coveredentities/De-identification/hhs_deid_guidance.pdf)

This guide is technical guidance, not legal advice; HIPAA scope and de-identification decisions belong to the client's privacy officer.
