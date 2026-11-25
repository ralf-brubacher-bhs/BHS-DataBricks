# Agents on Databricks: a basic guide

Oct 31, 2026 · @Ralf

## What an agent is and what it does

An agent on Databricks is a generative AI application where an LLM decides which steps to take and which tools to call to complete a task, instead of following a fixed flow. Everything runs inside the platform: the model, the tools and the data stay under Unity Catalog governance (permissions, lineage, audit).

An agent combines four pieces:

- **Model (LLM):** reasons and picks the next action. It can be a Foundation Model served by Databricks or an external model through the gateway.
- **Instructions:** the system prompt that sets the role, the rules and the tone.
- **Tools:** functions the agent can call: query tables, search documents, call APIs, run code.
- **Memory and context:** the conversation history and, optionally, persistent state.

Typical use cases: answering questions over documents (RAG), answering business questions by generating SQL, automating tasks that mix queries and actions, and orchestrating several specialized agents.

What sets it apart from a simple chatbot is the loop *reason → call a tool → observe the result → decide*, which repeats until it has the answer.

## How agents are built: the three current paths

Databricks now groups everything under **Agent Bricks**, its agent platform, and offers two paths for new agents: **Genie Agents** (low-code, over data) and **custom agents built with the Agent Bricks CLI** (code). The documentation, updated on October 13, 2026, marks the earlier products as *legacy*: Knowledge Assistant, Supervisor Agent and agents deployed on Model Serving ([Legacy](https://docs.databricks.com/aws/en/agents/legacy/)).

| Path | Who uses it | What gets built | How it is created | Status |
| --- | --- | --- | --- | --- |
| [Genie Agents](https://docs.databricks.com/aws/en/genie-agents/) (formerly Genie Spaces) | Data analysts | Natural-language chat over UC tables that returns SQL, results and charts; supports Volumes with documents | In the UI: pick tables, add instructions, example SQL, metrics and verified answers; measure with benchmarks | Recommended |
| [Custom agent with the Agent Bricks CLI](https://docs.databricks.com/aws/en/agents/custom-agents/agent-bricks-cli) | Engineers | Your own agent with LangGraph or the OpenAI Agents SDK, tools, memory and sessions | `agentbricks init` → `agentbricks dev` → `agentbricks deploy`; resources are declared in `agent.toml` | Recommended |
| [Knowledge Assistant](https://docs.databricks.com/aws/en/agents/agent-bricks/knowledge-assistant) and [Supervisor Agent](https://docs.databricks.com/aws/en/agents/agent-bricks/multi-agent-supervisor) | Maintaining existing agents | Document RAG and multi-agent orchestration | UI or CLI `databricks knowledge-assistants` / `supervisor-agents` | Legacy: don't use for new agents |
| Custom agent on Model Serving (MLflow `ResponsesAgent` + `agents.deploy`) | Maintaining existing agents | Code agent served as an endpoint | Notebook + MLflow + UC registration | Legacy: migrate to Databricks Apps |
|  |  |  |  |  |

Rule of thumb: if the question is “what does the data say”, start with a Genie Agent; if the agent must combine several sources, take actions or carry its own logic, write a custom agent that uses the Genie Agent as a tool.

## Tools (functions) an agent can use

Tools are what turn an LLM into an agent: each one is a named, described capability the model decides to call. In a custom agent they are declared in `agent.toml` as `[[tools]]` blocks with a `source` of kind `mcp`, `genie_agent`, `sandbox` or `uc_function`; your own Python tools are written directly in code ([Agent Bricks CLI](https://docs.databricks.com/aws/en/agents/custom-agents/agent-bricks-cli)).

| Tool | What it is for | Notes |
| --- | --- | --- |
| Genie Agent (`genie_agent`) | Business questions over governed tables, translated to SQL | The natural way for an agent to query structured data |
| [Genie One MCP](https://docs.databricks.com/aws/en/agents/mcp-tools/genie-mcp) | Natural-language questions across all governed data, grounded in the Genie Ontology (semantic layer) | MCP server managed by Databricks |
| Databricks SQL MCP | Running specific SQL, development and data engineering | Managed by Databricks |
| Unity Catalog function (`uc_function`) | Reusable business logic in SQL or Python, registered in UC with permissions and lineage | Supports `auth = "app"` only |
| [AI Search](https://docs.databricks.com/aws/en/ai-search/ai-search) | Retrieving unstructured text (RAG) | The option the current guide recommends for unstructured data |
| Sandbox (`system.ai.sandbox`) | Running code the agent itself writes, in isolation | Can be limited to specific tables with `policy.downscope` |
| External or custom MCP | Connecting your own or third-party APIs (Slack, GitHub, REST) | Custom MCP is hosted on Databricks Apps |

**Which identity each tool runs as.** With `auth = "user"` (the default) the tool uses the permissions of the person asking; with `auth = "app"` it uses the agent's service principal. For a client on Unity Catalog this matters: with `user`, UC row filters and column masks apply to each end user. Access to models, MCP servers and skills is also governed through [Unity Gateway](https://docs.databricks.com/aws/en/unity-gateway/) (guardrails, rate limits and usage tracking).

## Lifecycle: from idea to production

Databricks proposes five steps and recommends starting with the simplest design that works ([What is Agent Bricks?](https://docs.databricks.com/aws/en/agents/concepts/)):

1. **Define the use case and success criteria.** Which questions it must answer, with which data, and what a correct answer looks like.
2. **Build the first agent.** A Genie Agent from the UI, or `agentbricks init --framework langgraph|openai` for a custom agent.
3. **Evaluate and iterate with MLflow.** MLflow Tracing records every step (LLM and tool calls). `mlflow.genai.evaluate()` runs *scorers* over an evaluation dataset: LLM judges such as Correctness, Completeness or Fluency, your own scorers and expert feedback ([Evaluate and improve](https://docs.databricks.com/aws/en/mlflow3/genai/eval-monitor/)).
4. **Deploy.** `agentbricks deploy` publishes the agent to **Agent Runtime**, which runs on Databricks Apps: it provisions resources, grants permissions to the service principal and returns an authenticated endpoint ([Deploy agents](https://docs.databricks.com/aws/en/agents/deploy/)). It is queried through the invocation API, the Responses API or SQL.
5. **Monitor in production.** The same scorers run on a sample of real traffic, and the findings flow back into the evaluation dataset.

An operational detail: `agentbricks deploy` only grants permissions on what `agent.toml` declares. The tables behind a Genie Agent must be granted by hand; if a required grant is missing, the deployment stops and the previous version keeps running.

## Minimal custom agent example

The whole flow is four commands ([Quickstart](https://docs.databricks.com/aws/en/agents/quickstart)):

```bash
pip install databricks-agentbricks
databricks auth login --host https://<workspace-url> --profile client
agentbricks login --profile client

agentbricks init --framework langgraph sales-agent   # creates the project and agent.toml
cd sales-agent
agentbricks dev                                      # local server on :8000
agentbricks deploy sales-agent                       # publishes to Agent Runtime
```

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

Official Databricks documentation, consulted on October 31, 2026:

- [Agent Bricks: build agents](https://docs.databricks.com/agents/)
- [What is Agent Bricks?](https://docs.databricks.com/aws/en/agents/concepts/)
- [Agent Bricks quickstart](https://docs.databricks.com/aws/en/agents/quickstart)
- [Agent Bricks CLI](https://docs.databricks.com/aws/en/agents/custom-agents/agent-bricks-cli)
- [MCP servers and agent tools](https://docs.databricks.com/agents/mcp-tools/)
- [Deploy agents on Databricks](https://docs.databricks.com/agents/deploy/)
- [Genie Agents](https://docs.databricks.com/aws/en/genie-agents/)
- [Legacy agent offerings](https://docs.databricks.com/aws/en/agents/legacy/)
- [Evaluate and improve (MLflow 3)](https://docs.databricks.com/aws/en/mlflow3/genai/eval-monitor/)

The platform changed a lot in 2026 (Agent Runtime on Apps, Unity Gateway, Genie Agents). What older guides call `ResponsesAgent` and `agents.deploy` belongs to the legacy Model Serving path.
