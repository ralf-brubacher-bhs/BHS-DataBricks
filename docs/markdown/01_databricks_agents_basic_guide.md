# Agents on Databricks: a basic guide

Nov 27, 2026 · @Ralf

**Documentation verification:** verified against Microsoft Learn on Nov 27, 2026. Azure Databricks changes frequently; recheck links and preview/beta status before production use.

## What an agent is and what it does

An agent on Azure Databricks is a generative AI application where an LLM decides which steps to take and which tools to call to complete a task, instead of following a fixed flow. Azure Databricks provides managed compute, models, tools and state, while Unity Catalog can govern workspace data and resources (permissions, lineage and audit). External models or services can participate when configured and governed appropriately.

An agent combines four pieces:

- **Model (LLM):** reasons and picks the next action. It can be a Foundation Model served by Databricks or an external model through the gateway.
- **Instructions:** the system prompt that sets the role, the rules and the tone.
- **Tools:** functions the agent can call: query tables, search documents, call APIs, run code.
- **Memory and context:** the conversation history and, optionally, persistent state.

Typical use cases: answering questions over documents (RAG), answering business questions by generating SQL, automating tasks that mix queries and actions, and orchestrating several specialized agents.

What sets it apart from a simple chatbot is the loop *reason → call a tool → observe the result → decide*, which repeats until it has the answer.

## How agents are built: the two recommended paths

Azure Databricks provides two recommended paths for new agents: **Genie Agents** (low-code, over data) and **custom agents built with the Agent Bricks CLI** (code). The CLI is in Beta. The documentation marks earlier products as *legacy*: Knowledge Assistant, Supervisor Agent and agents deployed on Model Serving ([Legacy](https://learn.microsoft.com/azure/databricks/agents/legacy/)).

| Path | Who uses it | What gets built | How it is created | Status |
| --- | --- | --- | --- | --- |
| [Genie Agents](https://learn.microsoft.com/azure/databricks/genie-agents/) (formerly Genie Spaces) | Data analysts | Natural-language chat over UC tables that returns SQL, results and charts; supports files in UC volumes | In the UI: pick tables, add instructions, example SQL, metrics and verified answers; measure with benchmarks | Recommended |
| [Custom agent with the Agent Bricks CLI](https://learn.microsoft.com/azure/databricks/agents/custom-agents/agent-bricks-cli) | Engineers | Your own agent with LangGraph or the OpenAI Agents SDK, tools, memory and sessions | `agentbricks init` → `agentbricks dev` → `agentbricks deploy`; resources are declared in `agent.toml` | Recommended; Beta |
| [Knowledge Assistant](https://learn.microsoft.com/azure/databricks/agents/agent-bricks/knowledge-assistant) and [Supervisor Agent](https://learn.microsoft.com/azure/databricks/agents/agent-bricks/multi-agent-supervisor) | Maintaining existing agents | Document RAG and multi-agent orchestration | UI or CLI `databricks knowledge-assistants` / `supervisor-agents` | Legacy: don't use for new agents |
| Custom agent on Model Serving (MLflow `ResponsesAgent` + `agents.deploy`) | Maintaining existing agents | Code agent served as an endpoint | Notebook + MLflow + UC registration | Legacy: migrate to Databricks Apps |

Rule of thumb: if the question is “what does the data say”, start with a Genie Agent; if the agent must combine several sources, take actions or carry its own logic, write a custom agent that uses the Genie Agent as a tool.

## Tools (functions) an agent can use

Tools are what turn an LLM into an agent: each one is a named, described capability the model decides to call. In a custom agent they are declared in `agent.toml` as `[[tools]]` blocks with a `source` of kind `mcp`, `genie_agent`, `sandbox` or `uc_function`; your own Python tools are written directly in code ([Agent Bricks CLI](https://learn.microsoft.com/azure/databricks/agents/custom-agents/agent-bricks-cli)).

| Tool | What it is for | Notes |
| --- | --- | --- |
| Genie Agent (`genie_agent`) | Business questions over governed tables, translated to SQL | The natural way for an agent to query structured data |
| [Genie One MCP](https://learn.microsoft.com/azure/databricks/agents/mcp-tools/genie-mcp) | Natural-language questions across all governed data, grounded in the Genie Ontology (semantic layer) | MCP server managed by Databricks |
| Databricks SQL MCP (`system.ai.dbsql`) | Running SQL queries for development and data engineering | Managed by Databricks; check current preview and region availability |
| Unity Catalog function (`uc_function`) | Reusable business logic in SQL or Python, registered in UC with permissions and lineage | Supports `auth = "app"` only |
| [AI Search](https://learn.microsoft.com/azure/databricks/ai-search/ai-search) | Retrieving unstructured text (RAG) | The option the current guide recommends for unstructured data |
| Sandbox (`system.ai.sandbox`) | Running code the agent itself writes, in isolation | Can be limited to specific tables with `policy.downscope` |
| External or custom MCP | Connecting your own or third-party APIs (Slack, GitHub, REST) | Register the MCP service through Unity Gateway; Databricks Apps can host a custom MCP |

**Which identity each tool runs as.** With `auth = "user"` (the default for MCP, Genie Agent and sandbox tools) the tool uses the permissions of the person asking; with `auth = "app"` it uses the agent's service principal. Unity Catalog function tools support only `auth = "app"`. For a client on Unity Catalog this matters: with `user`, UC row filters and column masks apply to each end user. Access to models, MCP servers and skills is also governed through [Unity Gateway](https://learn.microsoft.com/azure/databricks/unity-gateway/) (guardrails, rate limits and usage tracking). For `auth = "user"`, deployments need Databricks Apps to forward the signed-in user's token; direct bearer-token calls do not work unless an app-auth tool is used.

## Lifecycle: from idea to production

Azure Databricks proposes five steps and recommends starting with the simplest design that works ([What is Agent Bricks?](https://learn.microsoft.com/azure/databricks/agents/concepts/)):

1. **Define the use case and success criteria.** Which questions it must answer, with which data, and what a correct answer looks like.
2. **Build the first agent.** A Genie Agent from the UI, or `agentbricks init --framework langgraph|openai` for a custom agent.
3. **Evaluate and iterate with MLflow.** MLflow Tracing records every step (LLM and tool calls). `mlflow.genai.evaluate()` runs *scorers* over an evaluation dataset: LLM judges such as Correctness, Completeness or Fluency, your own scorers and expert feedback ([Evaluate and improve](https://learn.microsoft.com/azure/databricks/mlflow3/genai/eval-monitor/)).
4. **Deploy.** `agentbricks deploy` publishes the agent to **Agent Runtime** on managed Databricks Apps compute. AgentKit's recommended `DurableAgentServer` serves the invocation API and provides durable, ordered, recoverable runs. The deploy provisions resources, grants permissions to the service principal and returns an authenticated endpoint ([Deploy agents](https://learn.microsoft.com/azure/databricks/agents/deploy/)).
5. **Monitor in production.** The same scorers run on a sample of real traffic, and the findings flow back into the evaluation dataset.

An operational detail: `agentbricks deploy` only grants permissions on what `agent.toml` declares. The tables behind a Genie Agent must be granted by hand; if a required grant is missing, the deployment stops and the previous version keeps running.

## Ontology: giving agents shared business meaning

[Genie Ontology](https://learn.microsoft.com/azure/databricks/genie/genie-ontology/) is the unified context layer that gives Genie One, Genie Code and agents using the Genie One MCP server a business-aware map of the organization. Databricks introduced it as generally available in November 2026.

An ontology does not replace the data model or replicate the warehouse. It describes how business concepts, metrics and assets relate so an agent can find the right governed surface, interpret the user's wording and avoid mixing incompatible definitions.

### Two kinds of knowledge

| Kind | Meaning | How it is created | Who controls it |
| --- | --- | --- | --- |
| **Learned knowledge** | Snippets extracted and maintained from assets and usage, such as metric views, dashboards, SQL query history and curated Genie Agents | Automatically discovered from approved sources and usage | Update or remove the source asset; learned snippets cannot be edited directly |
| **Modeled knowledge** | Explicit definitions for the concepts that must be correct | Metric views, domains, subdomains, Pages, governed tags and certification | Authored and governed in Unity Catalog and the Discover experience |

Learned snippets include metric definitions, authoritative-source hints and business rules. They receive an authority score from signals such as source, popularity and freshness. Modeled knowledge, certification and curated Genie Agents generally take precedence over learned knowledge when definitions conflict. If Genie cannot resolve a conflict, it may ask for clarification.

Both kinds are permission-aware. Learned snippets derived from Unity Catalog or workspace assets are only available to users who can access the source asset. External knowledge snippets, where enabled, are available to all account users and should therefore be used only for broadly authorized business context.

### Components of the modeled ontology

- **Metric views** define reusable measures and dimensions in one governed SQL object. They separate the KPI definition from the fields used to group or filter it. Every consumer can use the same calculation instead of recreating it in DAX, SQL or a prompt.
- **Agent metadata** adds `display_name`, `comment`, `synonyms` and `format` to fields and measures. Synonyms help Genie recognize terms such as "sales," "revenue" and "net sales."
- **Domains and subdomains** organize assets by business purpose, such as Sales, Finance or Operations. They help users and Genie One browse and select an appropriate area of business context.
- **Pages** are governed, authoritative definitions of terms and concepts. A Page can describe `Active Customer`, link to its metric view and Genie Agent, and cite examples or exceptions.
- **Certification and deprecation** mark assets that the organization trusts or considers outdated. These signals guide retrieval and conflict resolution.
- **Wikis** document individual tables and are useful for table-specific guidance. They are currently in Beta and must not be confused with the broader concept Pages.

### Recommended ontology design

Use this shape for a domain:

```text
Domain: Sales
├── Subdomain: Revenue
│   ├── Page: Gross Revenue
│   │   ├── Metric view: platinum.sales.revenue_metrics
│   │   └── Genie Agent: Sales Q&A
│   └── Page: Active Customer
│       ├── Metric view: platinum.sales.customer_metrics
│       └── Genie Agent: Customer 360
└── Subdomain: Pipeline
    ├── Page: Qualified Lead
    └── Page: Sales Forecast
```

Each Page should answer four questions:

1. **What does the term mean?**
2. **How is it calculated or governed?**
3. **Which assets are authoritative?**
4. **Which cases or exceptions are important?**

Keep Pages focused on business concepts. Keep joins, filters and aggregations in metric views or certified views. Keep implementation descriptions in data comments, not in the ontology body.

### Sample metric view

The following metric view demonstrates modeled knowledge for a sales domain. It uses a platinum sales fact and customer dimensions. The names are illustrative.

```sql
CREATE OR REPLACE VIEW platinum.sales.sales_metrics WITH METRICS LANGUAGE YAML AS
$$
  version: 1.1
  comment: "Certified sales KPIs"
  source: platinum.sales.fact_sale

  joins:
    - name: customer
      source: platinum.core.dim_customer
      'on': source.customer_sk = customer.customer_sk
      rely:
        at_most_one_match: true

    - name: calendar
      source: platinum.core.dim_date
      'on': source.order_date = calendar.date
      rely:
        at_most_one_match: true

  fields:
    - name: order_month
      expr: DATE_TRUNC('MONTH', source.order_date)
      display_name: "Order Month"
      comment: "Month in which the sale occurred"
      synonyms: ["month", "sales month", "order period"]

    - name: region
      expr: customer.region
      display_name: "Region"
      comment: "Customer operating region"
      synonyms: ["territory", "area", "geography"]

    - name: customer_segment
      expr: customer.segment
      display_name: "Customer Segment"
      comment: "Certified customer market segment"
      synonyms: ["segment", "market segment", "customer type"]

  measures:
    - name: gross_revenue
      expr: SUM(source.gross_amount)
      display_name: "Gross Revenue"
      comment: "Gross invoiced value before discounts and taxes"
      synonyms: ["revenue", "gross sales", "sales"]
      format:
        type: currency
        currency_code: USD

    - name: net_revenue
      expr: SUM(source.gross_amount - source.discount_amount)
      display_name: "Net Revenue"
      comment: "Gross revenue less approved discounts"
      synonyms: ["net sales", "realized sales"]
      format:
        type: currency
        currency_code: USD

    - name: active_customer_count
      expr: COUNT(DISTINCT CASE WHEN source.gross_amount > 0 THEN source.customer_sk END)
      display_name: "Active Customer Count"
      comment: "Distinct customers with positive gross sales"
      synonyms: ["active customers", "buying customers", "customer count"]
$$
```

This example demonstrates the governance pattern, not a complete physical data model. Before use, align the columns and joins with your warehouse and add row filters or column masks where required.

The metadata supports questions such as:

- “What were net sales by region last quarter?”
- “Show gross revenue and active customer count by customer segment.”
- “What was net revenue by month?”

The model should answer all three with the same `gross_revenue` and `net_revenue` definitions.

### Sample Page: Gross Revenue

Create the Page in the Sales domain or the Sales > Revenue subdomain.

```text
Title: Gross Revenue
Domain: Sales
Subdomain: Revenue
Synonyms: sales, invoiced sales, total sales
Status: Certified
Owner: Finance Data Steward

Description:
The gross, invoiced value before discounts and taxes.

Definition:
Gross Revenue equals the sum of gross_amount on platinum.sales.fact_sale.
It includes fulfilled, open and backordered invoices. It excludes tax,
freight and approved customer discounts.

Calculation:
SUM(gross_amount)

Authoritative assets:
- platinum.sales.sales_metrics.gross_revenue
- platinum.sales.fact_sale
- Sales Q&A Genie Agent

Exceptions:
- Cancelled invoices have gross_amount = 0.
- Returned items are separate from gross revenue.
- Use Net Revenue after approved discounts.

Related terms:
- Net Revenue
- Active Customer
- Order Month
```

In practice, put these values into the Discover Page UI, add governed links to the metric view and related assets, and mark the Page certified after the Finance data owner approves it.

### Sample Page: Active Customer

```text
Title: Active Customer
Domain: Sales
Subdomain: Customer
Synonyms: buying customer, customer with sales, purchasing customer
Status: Certified
Owner: Sales Operations

Definition:
An active customer is a distinct customer_sk with at least one
transaction having positive gross sales in the selected period.

Calculation:
COUNT(DISTINCT CASE
  WHEN gross_amount > 0 THEN customer_sk
END)

Authoritative assets:
- platinum.sales.sales_metrics.active_customer_count
- platinum.core.dim_customer

Exceptions:
Customer counts are dependent on the selected time field and filters.
Do not compare counts unless the period and effective-date rules match.

Related terms:
- Gross Revenue
- Net Revenue
- Customer Segment
```

This Page prevents common ambiguities such as counting every customer ever loaded into the dimension or counting customers who appear but never purchased.

### Choosing the right ontology asset

| Need | Use |
| --- | --- |
| Define one KPI consistently across users and tools | Metric view |
| Explain when to use a KPI and what it excludes | Page |
| Give an AI tool another name for a field or measure | `synonyms` in the metric view |
| Improve human-readable output | `display_name` and `format` |
| Organize a portfolio of metrics and agents | Domains and subdomains |
| Mark a definition as trustworthy | Certification |
| Document the purpose of one table | Unity Catalog comments or Wiki |
| Answer data questions using existing assets | Genie Agent |

### Ontology implementation sequence

1. **Inventory the data domain.** Select certified platinum tables and views. Exclude filter-only views and undocumented duplicates.
2. **Define metrics.** Create metric views for revenue, margin, customer, utilization and other approved KPIs.
3. **Add agent metadata.** Use plain-language comments, display names and controlled synonyms. Review whether the synonyms have domain-specific meanings.
4. **Organize assets.** Create domains and subdomains for the business function and add the relevant tables, metric views and Genie Agents.
5. **Create Pages.** Start with terms that cause disputes or repeated clarification. Link related and authoritative assets.
6. **Certify and deprecate.** Let domain owners approve the definitions. Mark superseded assets deprecated.
7. **Curate learned context.** Add example SQL, instructions and verified answers to the relevant Genie Agents. Keep stale agents restricted or deprecated.
8. **Test with citations and permissions.** Ask the same questions as multiple users and verify that snippets, UC masks and row filters produce the intended answer.
9. **Monitor and iterate.** Use traces, user feedback and production monitoring to identify missing terms, wrong metric choices and stale sources.

### How the ontology complements custom agents

A custom agent should not copy KPI formulas into Python or prompts when a governed metric view is available. Prefer this flow:

```text
User question
  -> Agent selects or asks the ontology-aware Genie One MCP tool
  -> Genie resolves the business term and authoritative assets
  -> Metric view or Genie Agent generates the governed result
  -> Agent cites the Page, metric view or snippet
  -> Agent applies its own workflow, such as summarizing or creating a task
```

For broad questions over many governed data assets, expose the Genie One MCP server to the custom agent. For one curated data domain, expose a specific Genie Agent as `genie_agent`. In both cases, use `auth = "user"` when the result must inherit each end user's Unity Catalog permissions. Use `auth = "app"` for app-owned actions or UC function tools, and grant only the minimum required privileges.

### Governance and limitations

- An ontology is permission-aware, but it does not replace Unity Catalog privileges or row and column filters.
- It may use external knowledge sources and Genie Search, where enabled. These features can have preview, regional or licensing constraints.
- Pages require supported regions and compliance profiles and do not support customer-managed keys. They should not contain PII or regulated data in names, descriptions, synonyms or body text.
- Learned snippets can change as assets and usage change. Modeled knowledge and certification provide the control points for critical definitions.
- Review external knowledge source coverage: snippets from external knowledge sources are account-wide rather than derived from per-user UC permissions.
- Verify preview status and region availability before production deployment.

## Minimal custom agent example

The core Agent Bricks workflow is after installing the Databricks CLI, Python 3.11 or above (Python 3.12 recommended), `uv`, and the Agent Bricks CLI ([Quickstart](https://learn.microsoft.com/azure/databricks/agents/quickstart)):

```bash
uv tool install databricks-agentbricks
databricks -v                                      # verify the Databricks CLI
databricks auth login --host https://<workspace-url> --profile client
agentbricks login --profile client

agentbricks init --framework langgraph sales-agent   # creates the project and agent.toml
cd sales-agent
agentbricks dev                                      # local server on :8000
agentbricks deploy                                   # publishes to Agent Runtime
```

The CLI records the project name in `agent.toml`, and the quickstart deploys it with `agentbricks deploy` without repeating the name. It creates a Databricks App named `agent-bricks-sales-agent`; the CLI also supports passing the name explicitly for scripts or existing projects.

`agent.toml` declares the managed resources. This example connects a Genie Agent as a tool, running with the permissions of the person asking, and turns on tracing, memory and sessions:

```toml
schema_version = 1

[agent]
framework = "langgraph"
server = "agentbricks"

[[tools]]
id = "sales_genie"
auth = "user"
source = { kind = "genie_agent", space_id = "<space-id>" }

[memory_store]
name = "sales-agent-memory"

[session_store]
name = "sales-agent-sessions"

[tracing]
experiment_name = "/Shared/agentbricks_traces/sales-agent"
```

A Unity Catalog function is the governed way to expose a business rule as a tool. The `COMMENT` matters: it is the description the LLM reads to decide when to use it.

```sql
CREATE OR REPLACE FUNCTION platinum.sales.customer_margin(customer_id STRING)
RETURNS TABLE (customer STRING, period STRING, margin_pct DOUBLE)
COMMENT 'Monthly gross margin for a customer, using the certified finance definition'
RETURN
  SELECT c.name, f.period, f.margin / f.net_sales * 100
  FROM platinum.sales.fct_sales f
  JOIN platinum.core.dim_customer c USING (customer_sk)
  WHERE c.customer_id = customer_margin.customer_id;
```

To bind it to the agent, add a `[[tools]]` block with `source = { kind = "uc_function", ... }` and `auth = "app"`; the exact `source` fields are in the CLI reference. Catalog and table names are illustrative.

## How it fits the client's platinum layer

An agent is only as reliable as the data it queries, so the platinum layer is its prerequisite, not a separate project. If a Genie Agent points at the hundreds of current views over gold, it inherits the same swamp: it will choose between redundant dims and give different answers to the same question.

> **Diagram:** target architecture · platinum layer shared by BI and agents. The interactive diagram is only available in the [online version](https://claude.ai/artifact/QbqBv4gBrM1d19JySrF22d).

Power BI and the agents consume the same certified layer; gold stays an internal source.

- **One source of truth for both consumers.** The Genie Agent is configured only with the conformed dims, their extensions and the certified views. Metric definitions live in UC (functions or metric views), not repeated in DAX and in prompts.
- **UC comments become part of the product.** Genie and LLMs read table and column descriptions to choose what to query; documenting platinum directly improves answer quality.
- **Security: watch the identity difference.** In Import mode, Power BI reads with the refresh identity, which is why audience filters move to RLS. An agent with `auth = "user"` queries live as each user, so UC row filters and column masks do apply there. Define the access rule once and map it to both mechanisms.
- **A natural pilot.** When the first platinum domain is piloted, a Genie Agent over that domain tests whether the model is understandable: if Genie is often wrong, a conformed dim or a clear description is usually missing.
- **The step 1 inventory helps here too.** Views classified as “filter only” should not be exposed to the agent; Genie instructions can cover that filter.

## Sources

Official Databricks documentation, consulted on November 27, 2026:

- [Agent Bricks: build agents](https://learn.microsoft.com/azure/databricks/agents/)
- [What is Agent Bricks?](https://learn.microsoft.com/azure/databricks/agents/concepts/)
- [Agent Bricks quickstart](https://learn.microsoft.com/azure/databricks/agents/quickstart)
- [Agent Bricks CLI](https://learn.microsoft.com/azure/databricks/agents/custom-agents/agent-bricks-cli)
- [MCP servers and agent tools](https://learn.microsoft.com/azure/databricks/agents/mcp-tools/)
- [Deploy agents on Azure Databricks](https://learn.microsoft.com/azure/databricks/agents/deploy/)
- [AgentKit and Agent Server](https://learn.microsoft.com/azure/databricks/agents/deploy/agent-server)
- [Agent Runtime](https://learn.microsoft.com/azure/databricks/agents/deploy/agent-runtime)
- [Genie Agents](https://learn.microsoft.com/azure/databricks/genie-agents/)
- [Legacy agent offerings](https://learn.microsoft.com/azure/databricks/agents/legacy/)
- [Evaluate and improve (MLflow 3)](https://learn.microsoft.com/azure/databricks/mlflow3/genai/eval-monitor/)
- [Genie Ontology](https://learn.microsoft.com/azure/databricks/genie/genie-ontology/)
- [Unity Catalog semantics](https://learn.microsoft.com/azure/databricks/uc-semantics/)
- [Create and query metric views](https://learn.microsoft.com/azure/databricks/uc-semantics/metric-views/create)
- [Agent metadata in metric views](https://learn.microsoft.com/azure/databricks/uc-semantics/agent-metadata)
- [Domains and subdomains](https://learn.microsoft.com/azure/databricks/uc-semantics/domains)
- [Pages](https://learn.microsoft.com/azure/databricks/uc-semantics/pages)

The platform changed a lot in 2026 (Agent Runtime on Apps, Unity Gateway, Genie Agents). What older guides call `ResponsesAgent` and `agents.deploy` belongs to the legacy Model Serving path.
