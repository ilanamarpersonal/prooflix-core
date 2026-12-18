# InsightIQ's Object Model and Palantir Foundry's Ontology

A comparison of InsightIQ's Object Model ([design](insightiq-ontology-design.md)) with the Ontology in
Palantir Foundry. Hebrew: [insightiq-vs-palantir-ontology.he.md](insightiq-vs-palantir-ontology.he.md).

Both are built on the same idea, and the design document says it plainly: the Object Model is "an
ontology in the Palantir sense". The main difference is scale and maturity. In Foundry the ontology is a
whole operational platform; in InsightIQ it is a smaller ontology layer on top of your own lakehouse.

## What's the same

Both turn tables into business **objects** (Customer, Account, Transaction) and share the main
building blocks:

| Concept | Palantir Foundry | InsightIQ |
|---|---|---|
| Object types and properties | ✓ | ✓ (defined in YAML in the workspace's `ontology/` folder) |
| Link types (one-to-many, many-to-many) | ✓ | ✓ (a property on each side, a link table, or computed with Spark SQL) |
| Action types (controlled edits) | ✓ | ✓ (set properties, create and delete objects, link and unlink them; changes go to an edits table, with an audit log) |
| Functions on objects | ✓ TypeScript and Python | ✓ Python in `functions/*.py`, published by an admin; as columns, and on a schedule |
| Automations | ✓ Automate | ✓ Entity Guard: when objects enter or leave a set or change, or a number crosses a line: notify and/or run an action |
| Data lineage | ✓ | ✓ (from a source table to the objects, guards and apps; guessed from names where a pipeline doesn't declare its tables) |
| Object sets ("search around") | ✓ | ✓ (up to 4 steps, saved privately or shared) |
| Fast search index | ✓ (Object Storage) | ✓ (OpenSearch) |
| AI on the ontology | ✓ AIP | ✓ AI Smart Search and the MCP server |

## Where they differ

**1. Where the data lives**
- **Foundry:** the ontology sits on Foundry's own datasets and object storage, so your data has to move
  into Foundry.
- **InsightIQ:** object types read your existing Delta tables in place, from any layer (bronze, silver or
  gold). Each type shows its layer as a badge. No data is copied, except the search index in OpenSearch.

**2. Apps built on the ontology**
- **Foundry:** has a large app ecosystem: Workshop (no-code apps), Slate, Quiver, Vertex graphs, maps,
  Object Explorer and others.
- **InsightIQ:** has search, object pages, object sets, exports, AI Smart Search with charts, and
  Proposals. Studio builds no-code apps (tables, filters, numbers, charts, text), with read functions as
  columns, action buttons and the selected object's details.

**3. Modeling depth**
- **Foundry:** has more advanced modeling: interfaces (types sharing a common shape), shared properties,
  value types, time-series and media properties, branching of ontology changes, and scenarios (what-if).
- **InsightIQ:** keeps it simple. A type is one table plus row rules (a filter, and the latest row per
  key), and the model is versioned in PostgreSQL.

**4. AI approach**
- **Foundry:** AIP lets you build AI logic and agents that can run actions and automations.
- **InsightIQ:** AI only *proposes*. Claude can suggest an action, but it runs only when the user clicks
  **Apply**. Sensitive values are always masked for Claude, even for admins, and it sees only types an
  admin opened to AI Assist. The same tools are available to outside AI apps (Claude Code, Claude Desktop)
  through the MCP server, with personal tokens.

**5. Security model**
- **Foundry:** very fine-grained, marking-based security across the whole platform: data lineage,
  classifications and object-level policies.
- **InsightIQ:** access is set per type in the wizard's Access step, with row rules and masking of
  sensitive properties. Shared object sets run with each viewer's own access, and everything is audited.

**6. Automation and integration**
- **Foundry:** has Automate (triggers and alerts), webhooks, writeback to external systems, and the
  Ontology SDK (OSDK) for building apps in code.
- **InsightIQ:** offers scheduled Spark pipelines for computed links, background exports (CSV or Parquet,
  up to 5 million rows), MCP, scheduled read functions, and **Entity Guard**: when objects enter or leave an
  object set or change (by a pipeline or an action), or a number crosses a line, notify a channel and/or run an
  action on each object, as the guard's owner. It has no SDK or writeback yet.

**7. Cost and openness**
- **Foundry:** commercial, closed and expensive. It runs on Palantir's platform.
- **InsightIQ:** part of your own stack (FastAPI, Delta, DuckDB, Spark, PostgreSQL, OpenSearch), with all
  the code in your repositories. The chart library is Apache ECharts, which is free for business use.

## In short

Palantir's ontology is a whole *operating system* for an organization: model, apps, automation and AI.
InsightIQ's Object Model covers its core on your existing lakehouse, without moving data: objects, links,
actions, functions, search and object sets. On top of it sits a deliberately cautious AI layer: it only
proposes, masks sensitive values, and audits everything.

The main gaps compared to Palantir:

- more of Workshop in Studio (more kinds of widget, forms of your own);
- webhooks into Prooflix and writeback to outside systems;
- lineage column by column;
- interfaces and shared properties;
- an SDK for developers.
