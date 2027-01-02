# InsightIQ Object Model: product design

Status: **phases A to D built** (sections [12](#12-phase-a-what-is-built) to [15](#15-phase-d-what-is-built)); phase E is proposed. This document describes the first product
in InsightIQ: an ontology that turns lake tables into business **objects** (a *Customer*, an
*Account*, a *Transaction*), the **links** between them and the **actions** allowed on them,
built step by step in a guided GUI and used by people, Python tasks and AI Assist.

**Name.** People see this product as the **Object Model** (the tab, page titles and messages).
It is an ontology in the Palantir sense, and the code keeps that name: the `ontology` tab id, the
`/api/ontology` routes, the workspace's `ontology/` folder and `ontology.py`.

The images are in [images/insightiq-ontology/](images/insightiq-ontology/), drawn by its `draw.py`.

![The ontology in Prooflix, end to end](images/insightiq-ontology/overview.svg)

## 1. Why an ontology

An object is a row plus its meaning: names and descriptions written by people, a stable
identity, named relationships, permissions and allowed actions. Defining that once, and
using it everywhere, gives:

- **People** a search box and object pages, not table names and joins.
- **AI Assist** tools with meaning written down (`search_objects`, `list_links`), so it doesn't
  guess joins, units or status codes, and it can't read past the user's permissions.
- **Applications and tasks** one definition of "customer", which survives table renames.

Free-form analytics stays in the SQL Editor. The ontology is for
finding, navigating and acting on individual things.

## 2. Terms

| Term | Meaning | Example |
|---|---|---|
| Object type | A kind of thing, backed by one Delta table | *Customer*, from `tenant1.bronze.customers_raw` |
| Object | One instance of a type, identified by its primary key | `Customer:10442` |
| Property | A named, typed, described field mapped to a column | *Full name* ← `full_nm` |
| Row rules | How the source table's rows become objects: a filter, and *latest row per key* | keep the newest `_ingested_at` per `cst_id` |
| Link type | A named relationship between two types | *Customer* **owns** *Account* (one to many) |
| Action type | A controlled change with parameters, rules and permissions | *Flag account* |
| Object set | A saved query: a type, filters and "search around" steps | Customers in Haifa → accounts → transactions > 10,000 |
| Source layer | Where the table sits in the medallion: bronze, silver or gold | shown as a badge on every type |

## 3. Sources from any layer

An object type can be backed by **any Delta table registered in Unity Catalog, in bronze,
silver or gold**. Gold is often the cleanest choice, but not the only valid one:

- **Bronze** has the freshest data and every raw field, so it suits operational objects
  (an incoming payment, a raw device event) and early modelling, before a gold table exists.
- **Silver** is cleaned and conformed, which is often all an object needs.
- **Gold** is business-ready: one row per entity and checked keys.

The difference between layers is not *whether* a table can be used, but *what the wizard
must check and offer* to turn its rows into clean objects.

![Bronze, silver and gold tables become objects through row rules](images/insightiq-ontology/layers.svg)

### 3.1 What changes with the layer

| | Bronze | Silver | Gold |
|---|---|---|---|
| Rows per key | Often many (every change appended) | Usually one, sometimes history | One |
| Typical row rule | **Latest per key** by an ordering column, and a filter for deletes (`_op <> 'D'`) | Optional latest per key, filter on `is_current` | None |
| Column types | Often strings: the wizard offers **casts** and shows how many values fail | Mostly typed | Typed |
| Key check | Uniqueness checked **after** the row rules | Same | Same, expected to pass at once |
| Default access | **Restricted** to the owner and admins until step ⑤ is saved (raw data may hold unmasked personal fields) | Workspace default | Workspace default |
| Badge on the object page | `bronze · raw` (amber) | `silver · cleaned` (slate) | `gold · curated` (yellow) |
| Query cost | Highest (row rules run on every read until it is indexed) | Medium | Lowest |

The layer is read from the table's schema name (`bronze`, `silver`, `gold`), or from a table
property `prooflix.layer` when the schema name doesn't say. A table with no layer shows as
`unclassified` and is treated like bronze (all checks, restricted by default).

### 3.2 Row rules

Row rules are the one thing that makes bronze and silver tables usable as objects. They are
declarative, chosen from the GUI, and compiled by the server into one read-only query, the
**object view**:

```sql
SELECT cst_id, full_nm, TRY_CAST(bal_amt AS DECIMAL(18,2)) AS balance, ...
FROM delta_scan('…/bronze/customers_raw')
WHERE _op <> 'D'                                   -- filter
QUALIFY row_number() OVER (PARTITION BY cst_id ORDER BY _ingested_at DESC) = 1  -- latest per key
```

- **Filter**: one boolean expression on the source's columns, validated
  (one expression, only the source's columns, run with no rows first).
  The wizard offers examples made from the table's own columns (`NOT _deleted`, `country = 'value'`).
- **Latest per key**: an ordering column (a timestamp, a sequence or a version) and a
  direction. Ties are reported as a problem, because they make an object change at random.
- **Casts**: per property, with `TRY_CAST`, and the number of values that fail is shown.

Every read of the type (search, object page, links, AI tools, indexing in later phases) goes
through the object view, so an object looks the same everywhere.

### 3.3 Mixing layers

Links may connect types from different layers (a bronze *Payment* to a gold *Account*).
The Review step shows a **mixed layers** note on such links, since the two sides can be
refreshed at different times and a link may briefly point to an object that doesn't exist
yet.

### 3.4 When a bronze-backed type gets heavy

If the Review step measures a slow object view (a large table with latest per key), it
suggests building a silver or gold table for it in IngestIQ and switching the source later.
Switching the source keeps the type's API name, properties and links, so object sets, links
and AI tools don't change.

## 4. Where it lives in InsightIQ

| Group | Tab | Who | Purpose |
|---|---|---|---|
| **Model** | Object Model | Data owners, admins | The object model graph, the guided wizard, publishing |
| **Explore** | Objects | Everyone given the tab | Search, object pages with properties, links, history and actions |
| | Object sets | Everyone given the tab | Saved filters and "search around" steps, with export |

They are added to `SCREENS` and `GROUPS` (`packages/ui/src/app/screens.ts`) for `insightiq`,
and to `PRODUCT_TABS` and `TAB_PATHS` in `auth.py`, which makes InsightIQ's portal tile
active instead of "coming soon".

## 5. The Model flow, step by step

### 5.1 The Object Model tab: the graph

The tab opens on a graph of the workspace's ontology: object types as cards (icon, name,
number of objects, layer badge, draft or published), links as labelled arrows. A list view
shows the same with a search box. **New object type** starts the wizard; clicking a type opens
it in the wizard at the step you click.

![The Object Model tab: the graph of object types and links](images/insightiq-ontology/model-home.svg)

### 5.2 The wizard

Six steps along the top. Each step has a form on the left, a **live preview** of a real
sample object on the right, and **checks** under the form that run against the data. A
failing check that would make objects wrong **blocks** Next; one that is only a risk is a
**warning** the user can accept. The draft is saved after every step, so the user can stop
and come back, and two people can't overwrite each other's draft (the server answers `409`).

![The six steps of the wizard and their checks](images/insightiq-ontology/wizard-steps.svg)

#### ① Source

Choose the table from the catalog, in any layer. The picker shows bronze, silver and gold
side by side with their badges, row counts and last update. The right side shows the columns
and 20 sample rows.

![Step 1: choose a source table from any layer](images/insightiq-ontology/step-1-source.svg)

| Check | Severity |
|---|---|
| The table exists in Unity Catalog and the user may read it | block |
| The table is a Delta table | block |
| The table's layer, and what it means for the next steps (shown as a note) | info |
| Another type already uses this table | warning |

#### ② Identity and row rules

Name, plural, description, icon and colour; the **primary key**; the **title property**;
and, for tables that need them, the **row rules** (filter, latest per key). The step shows
the numbers that matter, before and after the rules: rows, distinct keys, duplicates, empty
keys.

![Step 2: identity, row rules and the key check](images/insightiq-ontology/step-2-identity.svg)

| Check | Severity |
|---|---|
| The key is never empty, after the row rules | block |
| The key is unique, after the row rules (shows how many duplicates and examples) | block |
| With latest per key: no ties on the ordering column | warning |
| The filter is one valid expression on this table's columns | block |
| The API name is valid and free in this workspace | block |
| The title property is not marked sensitive | warning |

When the key isn't unique on a bronze or silver table, the step offers **Use latest per key**
with the likely ordering columns (`_ingested_at`, `updated_at`, `_commit_version`) already
suggested.

#### ③ Properties

A grid with one row per column: include or not, display name, API name, description, type
(with a **cast** for string columns), unit, **searchable** and **sensitive**. **Suggest with
AI Assist** proposes names, descriptions, types and the sensitive flag from column names and
sample values; each proposal is accepted or edited, as with **Apply changes** today. This is
where the meaning AI Assist relies on later is written down.

| Check | Severity |
|---|---|
| Each cast: how many values fail (shown per column), over 1% | warning |
| Column names that look personal (`id_number`, `phone`, `email`) not marked sensitive | warning |
| Every property has a description | warning |
| Unique API names | block |

#### ④ Links

**Add link**: the target type, the names in both directions (*owns* / *owned by*), and how
it is stored: a column in this table, a column in the other one, or a join table. The server
runs the join on the two object views and shows the match rate, the cardinality it found and
the rows that don't match. Suggestions come from column names that look like keys. (Built in
phase A: a type whose column is named like another type's key gets a suggested link, shown dashed
on the graph, in a list under it and as chips in this step; one click adds it to a draft.)

![Step 4: a link with its match rate and cardinality](images/insightiq-ontology/step-4-links.svg)

| Check | Severity |
|---|---|
| The join columns exist and have compatible types | block |
| Match rate below 95% (the threshold is a system parameter) | warning |
| The cardinality found contradicts the declared one | block |
| The two sides are in different layers | info |

#### ⑤ Access

Who can see the type, each sensitive property and, from phase B, each action, using the
existing roles and users. **View as user** shows the preview object exactly as a chosen user
would see it, with masked properties. Bronze-backed types start restricted to the owner and
admins (section 3.1) until this step is saved.

#### ⑥ Review and publish

A diff against the published version (types, properties, links and rules added, changed or
removed), every check run again on the **whole** table in a background job with progress,
and the object view's measured speed. **Publish** writes the definition, records the version
and, from phase C, starts indexing.

![Step 6: review the diff, run the full checks, publish](images/insightiq-ontology/step-6-publish.svg)

| Check | Severity |
|---|---|
| Any blocking check from steps ① to ⑤, on the whole table | block |
| A removed property or link is used by a saved object set | warning (lists them) |
| The object view takes more than 2 seconds on the whole table | warning, with the suggestion in section 3.4 |

## 6. The definition file

Following principle 4, the GUI configures and the output is a readable file in the
workspace, one per object type, in `ontology/`. Drafts are
kept in `ontology/.drafts/`. A file can also be edited by hand and is validated the same way.

```yaml
# ontology/customer.yaml (written by InsightIQ's Object Model tab)
api_name: Customer
plural: Customers
description: A person or company that holds accounts at the bank.
source:
  table: tenant1.bronze.customers
  layer: bronze # read from the schema when saved
  rows:
    filter: "_op <> 'D'"
    latest_by: _ingested_at # the newest row per key (latest_desc: false for the oldest)
primary_key: customer_id
title: full_name
properties:
  - {api_name: customer_id, column: cst_id, description: The customer's number}
  - {api_name: full_name, column: full_nm, searchable: true, description: The full name as registered}
  - {api_name: balance, column: bal_amt, type: decimal, unit: ILS} # type: a cast (TRY_CAST)
  - {api_name: national_id, column: id_number, sensitive: true}
links:
  - api_name: accounts
    target: Account
    cardinality: one-to-many # or many-to-one, one-to-one
    reverse: owner # its name seen from Account
    from_property: customer_id
    to_property: owner_id # a property of Account
```

Type names start with a capital letter (`Customer`, `BankAccount` → `bank_account.yaml`);
property and link names with a small letter. Casts: `string`, `integer`, `number`, `decimal`,
`boolean`, `date`, `timestamp`. Access per type (`access:`) comes with phase B.

## 7. The Explore flow

- **Objects**: one search box across all types the user may see, results grouped by type,
  facets on the left (type, layer, searchable properties).
- **Object page**: the title, type, layer badge and key properties at the top; tabs for
  **Properties**, **Links** (a list, and a graph that expands one hop at a time), **History**
  (the object at earlier Delta versions, and edits from phase B) and **Actions**.
- **Object sets**: start from a type, add filters, add **Search around** steps, see the count
  after each step; save, share, export to CSV, or open as SQL in IngestIQ's SQL Editor (a
  `productHref` link with `?sql=`).

![Explore: an object page with its links](images/insightiq-ontology/explore-object.svg)

## 8. AI Assist

On InsightIQ's screens AI Assist gets ontology tools generated from the published
definitions: `search_objects`, `get_object`, `list_links`, `aggregate` and, from phase B,
`propose_action`.

- Tools call the Object API **as the signed-in user**: the same permissions and masking.
- Answers link to object pages.
- Actions are only proposed; a person applies them.
- Text found in objects is data, never instructions.
- Each call is limited in rows and time, and audited.

## 9. Server

The routes as built are listed in [server.md](server.md); this was the plan. New routes in IngestIQ's server under `/api/ontology`, each in `TAB_PATHS` (principle 8):
building and publishing belong to the `ontology` tab, reading objects to `objects` and
`object-sets`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/ontology/types` | Published types (and drafts for the `ontology` tab) |
| GET, PUT, DELETE | `/api/ontology/drafts/{type}` | A draft, saved per step (`409` when it changed meanwhile) |
| POST | `/api/ontology/drafts/{type}/check` | Run one step's checks on a sample, or all on the whole table (a background job) |
| POST | `/api/ontology/drafts/{type}/preview` | Sample objects through the draft's object view, as a chosen user |
| POST | `/api/ontology/drafts/{type}/suggest` | AI Assist proposals for properties and links |
| POST | `/api/ontology/drafts/{type}/publish` | Validate, write `ontology/<type>.yaml`, record the version |
| GET | `/api/ontology/objects/{type}/{pk}` | One object, masked for the user |
| POST | `/api/ontology/objects/{type}/search` | Filters, text, sort, paging |
| GET | `/api/ontology/objects/{type}/{pk}/links/{link}` | Linked objects, paged |
| POST | `/api/ontology/object-sets/run` | Run a set (filters and search-around steps) |

- Reads go through DuckDB over Delta, read-only, off the event loop (principle 20), with row
  and time limits. **Principle 3 lists the readers DuckDB may serve; this change adds the
  ontology to that list.**
- Row rules, casts and filters are compiled by the server; the client never sends SQL.
- Tests cover every route, signed in and out.

## 10. Phases

| Phase | Delivers | New infrastructure |
|---|---|---|
| A (**built**) | The tabs, the wizard (steps ① to ④ and ⑥), object views over any layer, object search and object pages, YAML definitions | none |
| B (**built**) | Access (⑤) with masking, actions with an edits table, audit; versions of the definitions in PostgreSQL | PostgreSQL |
| C (**built**) | Indexing through the object view, following new Delta versions; fast search and autocomplete | OpenSearch |
| D (**built**) | Object sets, links precomputed by Spark, background exports | none |
| E (**built**) | AI Assist tools, and an MCP server over the Object API | none |

Phase A is useful on its own: one type from any layer, searchable and with object pages.

## 11. Open questions

1. Should admins be able to forbid a layer for objects (for example "no bronze in
   production"), as a system parameter?
2. Drafts in `ontology/.drafts/` are files in the workspace repository: should they be
   ignored by git, or committed so drafts are shared between machines?
3. Should a bronze-backed type be allowed into AI Assist's tools before its access step is
   saved, or only after?
4. The match-rate threshold for links (95%): one system parameter, or per link?

## 12. Phase A: what is built

- **Server**: `prooflix/ontology.py` (definitions, files, object views, checks, search) and
  `prooflix/api/ontology.py` (routes, listed in [server.md](server.md)); access through the new
  `ontology` and `objects` tabs (`TAB_PATHS`, `PRODUCT_TABS`), so InsightIQ's portal tile opens.
- **Client**: InsightIQ's **Object Model** tab (graph or list, details, the wizard) and **Objects**
  tab (search, object pages with links both ways). See [client.md](client.md).
- **Tests**: `tests/test_ontology.py` (a bronze table with repeated keys, a deleted row and text
  amounts; a silver table; links, masking and access).
- Measured on the local banking data (65 million customers, 117 million accounts, 398 million
  transactions): the identity checks take about 1.5 s, a link check about 4 s, a search about 2 s
  and an object page under 0.5 s.

Different from the design above, for now:

| Design | Phase A |
|---|---|
| ⑤ Access, with *View as user* | Not built: sensitive properties are masked for everyone but admins; bronze types are not restricted |
| *Suggest with AI Assist* in ③ and ④ | Not built (the wizard says *later phase*) |
| The full checks of ⑥ as a background job | Run in the request (each query is stopped after 30 seconds) |
| *Delta table* blocks | A warning: Parquet tables of the catalog work too, without history |
| Links stored as a join table | Only a property on each side |
| Object sets tab, History and Actions tabs on an object page | Phases B and D |
| `409` for a type name already in use | Publishing a new type over a published one answers `409`; the draft itself may share the name |

## 13. Phase B: what is built

- **The database**: PostgreSQL (`PROOFLIX_DATABASE_URL`, `_USER`, `_PASSWORD`; bundled in the Helm
  chart, a Docker container locally). `prooflix/ontology_store.py` keeps, per workspace: a numbered
  version of every publish (who, when, the definition), the edits actions make, and the audit log.
  The YAML files stay the definitions the server reads; the database holds their history. Without
  it, everything of phase A works and actions, versions and the audit log say they need it.
- **Wizard**: two new steps before Review. **Actions** (⑤ in this build): an action sets one or more
  properties of one object, with optional choices, who may run it (admins only when nobody is
  chosen) and a reason. **Access** (⑥): who sees the type and who sees its sensitive properties, by
  role or user, with *View as user*. Bronze and unclassified types start with admins only.
- **Objects**: hidden types are left out everywhere; sensitive properties are masked unless the
  type's access names the user; action buttons, an **edited** badge on changed properties, and a
  **History** tab.
- **Audit log** (admins): publish, unpublish, action (sensitive values masked), sensitive reads
  (object pages, search results, links) and *view as user*.
- **Edits never touch the lake** (principle 3): they are laid over objects when they are read (§22).
  Fast search (the index) matches the table's values and shows the edited ones.
- **Busy buttons**: the shared `Button` has `loading` (a spinner, not clickable), used by the
  wizard's Next, Save draft and Publish, *Add link* and the action dialog.

Not built yet: versions as a page of their own (the details panel shows the latest number), a
pipeline task that writes edits back into a table, and fast search on edited values.

## 14. Phase C: what is built

- **Opt-in per type**: a **Fast search** switch on the Review step (`index: true` in the YAML). Other
  types keep searching the lake through DuckDB.
- **The index** (`prooflix/search_index.py`, OpenSearch 2.19): one per type, behind an alias. A full
  build fills a new index from the object view (row rules and casts included) and swaps the alias in
  one step; searchable properties are analysed for search-as-you-type, other properties stored for
  display, sensitive ones left out. Results still go through access, masking and actions' edits.
- **Keeping up without Change Data Feed**: every minute (with `PROOFLIX_SCHEDULER`) the server
  compares each indexed table's Delta version with the indexed one, reads the keys in the files the
  new versions added or removed, and re-indexes only those objects (deleting the ones the row rules
  no longer give). A schema change, vacuumed files, more than a million changed keys, or a changed
  definition rebuild the index. Parquet tables rebuild when their files change.
- **Jobs**: one at a time, with progress, **Rebuild** and **Cancel** in the details panel; a
  cancelled build isn't restarted until Rebuild or a publish, a failed one is retried after
  10 minutes. A half-built index is always deleted.
- **Search**: typo tolerant (fuzzy) and prefix matching; groups are marked **fast search**; if
  OpenSearch can't be reached, the lake is searched and the group says so. **Autocomplete** under
  the search box, from the indexed types the user may see.
- **Measured locally**: 5,000 objects index in about a second, a search answers in about 150 ms and
  autocomplete in about 30 ms; the 65-million-row Customer type indexes at about 40,000 objects a
  second (about 28 minutes for a first build).

Not built: Change Data Feed (versions are followed through the Delta log instead), facets and
aggregations from the index, and more than one OpenSearch node.

## 15. Phase D: what is built

- **Links stored in tables**: a link can be a property on each side (as before), a **link table**
  your pipelines build (two key columns; many-to-many allowed), or **computed**: Spark SQL written in
  the Links step, giving `from_key` and `to_key`. Publishing writes one pipeline per computed link
  (`pipelines/object-link-<type>-<link>.yaml`, the GUI's output like an ingestion job) calling the
  platform task `prooflix.tasks.link_tables:build` (it ships with Prooflix; it used to be workspace code), which runs the SQL on Spark into
  `<catalog>.gold.link_<type>_<link>`, on the link's cron schedule. Only admins publish new or changed
  computed SQL (it runs on Spark, principle 14). Until its table is built, object pages say so.
- **Object sets** (the **Object sets** switch on the Objects page): a type with filters, then up to
  four *search around* steps with filters, the count after each step, a page of the last step's
  objects, **Open in SQL Editor**. Saved privately or **shared** (anyone with the Objects tab can save
  and share); a shared set runs with each viewer's own access and masking. Saved sets live in the
  object model's database.
- **Exports**: CSV or Parquet of a set's last step, in the background with progress, edits laid over
  and masking applied, up to 5 million rows, downloadable by the person who started it (or an admin)
  for 24 hours, audited.
- **Rebuild all fast search** in the Object Model header.
- **Measured locally**: customers in Haifa (6.5 million of 65 million) → their accounts over 20,000
  (1.2 million) counts in 0.8 s; exporting those 1.2 million accounts to CSV (106 MB) takes 5 s.
- **Safety found while testing**: an index build now checks its document count before it is swapped
  in, and OpenSearch no longer creates `prooflix-*` indexes on its own.
  When the watcher starts, it removes its workspace's indexes that no alias points to (builds cut
  off when the server stopped), keeping any build that is running.

Not built: graph analytics beyond what the computed SQL expresses.

## 16. Phase E: what is built

- **AI Assist on every InsightIQ screen** (one panel, placed by the router's `Screens`, so a new
  screen has it too): the AI Assist panel is a chat about objects ("which customers in Haifa have accounts over 20,000?"), and the top
  bar's *Ask AI Assist…* box asks it. Claude answers with eight tools over the Object API:
  `list_object_types`, `search_objects`, `get_object`, `list_links`, `run_object_set` (counts per
  step and the first objects), `aggregate_objects`, `show_chart` and `propose_action`. On an object's
  page the question says which object is on screen.
- **Charts**: `aggregate_objects` counts, sums, averages, min or max of a set's objects per group (a
  property, a date by day/week/month/quarter/year, optionally split by a second property; the top 50
  groups and 8 splits). A group or split can be a property of a type an earlier step came from,
  `Type.property`: each object is joined to the one it was reached from (through the link's table too),
  so "the highest balance per city" groups accounts by their customer's city and returns a `result_id`. `show_chart` draws one of those results as a bar,
  horizontal bar, stacked bar, line, area, pie or donut chart under the answer (at most 4 per answer).
  The numbers come from the aggregate on the server, never from the model, and sensitive properties can't
  be grouped or summed. The chart (`DataChart` in `@prooflix/ui`, drawn with Apache ECharts, Apache-2.0) shows exact values
  on hover, switches kind without asking again (the chart morphs), shows the numbers as a table and
  downloads as PNG. `show_chart` is not offered over MCP.
- **Only types an admin opens**: the wizard's Access step has *Open to AI Assist* (`ai: true` in the
  definition); only an admin can turn it on (publishing it otherwise answers `403`). It starts on in a
  type an admin creates, and off in anyone else's. Types it is off for don't exist for the tools.
- **As the user sees it, sensitive never**: the tools run with the asking user's access (types,
  row rules, links), and sensitive properties are always `••••` for Claude, even when the user is an
  admin, and can't be filtered on.
- **Propose only**: `propose_action` checks the action, the user's permission and the values like
  running it would, then returns a proposal card. **Apply** runs the action as the user (with
  Claude's reason); **Dismiss** drops it. Nothing changes otherwise.
- **Answers link to objects**: Claude writes `[[Type:key|label]]`, shown as links to object pages.
- **Audited and bounded**: each question (`ai_question`) and each tool call with its input and any
  error (`ai_tool`) is in the audit log; one question gets at most 8 requests to Claude, 24 tool calls
  and 25 objects per call. Object values are given to Claude as data, never instructions.

**Answers you can check**: every `run_object_set` and `aggregate_objects` result is a numbered source (Q1, Q2…, at
most 12): Claude gets the id, the user gets the query (the object set and what it measured per group; taken out of
the result before Claude or an MCP client sees it, `object_assist.take_source`). Answers cite them after a number,
`59 accounts [Q1]`: the panel draws each as a chip that opens the objects behind the number in Object sets (with a
metric's filters), and lists the queries under the answer (**How this was found**). A chart carries its query too:
clicking a bar opens that group's objects, **See the objects** all of them, and **Save to Studio** (users with the
Studio tab) makes a private Studio app with that chart (a number when it has no groups) and opens it in the editor.
Charts are still drawn only when asked for.

Aggregates beyond counts: `aggregate_objects` takes a property's sum, average, minimum or maximum, or one of the
type's metrics (`measure`, §21).

## 17. Phase E: the MCP server

- **The same tools outside Prooflix**: `/mcp` serves the object tools (all but `show_chart`) over MCP (Streamable HTTP,
  stateless, JSON replies) for Claude Code, Claude Desktop or your own agents. Objects come with the
  `url` of their page in InsightIQ.
- **Off until an admin turns it on**: `PROOFLIX_MCP` in Settings & Management → System (restart);
  while off, `/mcp` answers `404` and no token can be created.
- **Personal tokens**: in InsightIQ, Objects → **Connect an AI app**, a user creates a token per app
  (7 to 365 days), shown once with Claude Code's `claude mcp add` command and a JSON configuration.
  Only its SHA-256 is kept (`PROOFLIX_HOME/mcp_tokens.json`, mode 600). A token acts as its user as
  they are now (role, tabs, access; disabled users can't), needs the Objects tab, can be revoked, and
  a deleted user's tokens are revoked with them. Admins see and revoke everyone's.
- **The same limits as AI Assist**: only types opened to AI Assist, sensitive values always masked,
  actions only proposed. Browser origins other than local pages and Prooflix's are refused (DNS
  rebinding); 120 calls a minute per token.
- **Proposals in Prooflix**: `propose_action` keeps the proposal in the object model's database;
  Objects → **Proposals** lists the user's own for 7 days, with **Apply** (runs the action as the user,
  checked again, once) and **Dismiss**.
- **Audited**: connections (`mcp_connect`, with the client's name), each call (`mcp_tool`, with the
  token's name), tokens created and revoked, proposals applied and dismissed.

Not built: OAuth (claude.ai's connectors need it and a public address), notifications when a
proposal arrives.

## 18. Functions on objects (Smart Fields & Actions)

In the UI this is **Smart Fields & Actions** (Act menu): smart fields are read functions, actions are action functions; the code, the API and the `/functions` address keep the name functions.

- **Python in the workspace**: `functions/*.py`, versioned with the YAML definitions. A function is
  marked `@function(on="Customer", ...)` (from `prooflix_functions`) and takes the object and
  `objects`, which reads objects (`get`, `links`, `find`) with the caller's access.
- **Read functions** (`returns` number, string, boolean or json) compute a value: shown on the
  object page under **Smart fields**, and called by AI Assist and MCP (`call_function`, sensitive values
  always masked). **Action functions** (`kind="action"`, `params`, `allowed`) set properties of any
  objects the user sees through `edits.set(obj, property, value)`: the user previews the changes,
  then applies them; they are checked like an action's and recorded as edits (`fn:<name>`).
- **Only published code runs**: an admin publishes a module in Act → **Smart Fields & Actions** (its code
  is kept, versioned, in the object model's database), so editing the file changes nothing until it
  is published again. Admins test-run the file on one object before publishing. The server reads
  `@function` settings with `ast`, never importing workspace code to list it.
- **Edited in InsightIQ or in the workspace**: admins create a module (**New module**: a file name and
  the type of its starter read function), edit its code on the Smart Fields & Actions page and save it, or delete
  a file (a published one stops running first, and its stored values go). Saving writes `functions/<module>.py` and runs nothing; a save is
  refused (`409`) when the file changed since it was opened, so nobody's edit is silently undone.
- **Isolated runs**: each run is a separate Python process with no environment (none of the server's
  secrets), a temporary folder, CPU, memory and 20-second limits, at most 500 object reads and 1,000
  edits. It reads objects only by asking the server. It runs as the server's operating-system user
  without network isolation: that is why only admins publish.
- **Columns**: a read function that returns a number, text or yes/no can be a column of an object
  set's results, of a type's search results (**Smart fields** above them) and of a Studio table (ticked
  with the properties as `fn:<name>`). Its values are computed for the rows on screen only (at most
  100), in one process per module, with the viewer's access; such a column can't sort or filter.
- **Scheduled functions**: `schedule="0 2 * * *"` (cron, UTC) on such a read function computes it for
  every object of its type (at most 100,000) on that schedule, as soon as it is published, and on
  **Run now** (admins); one run at a time, in batches of 100 objects. Its values are stored in the
  object model's database (`prooflix_function_value`, replaced by each run; a failed run keeps the
  last ones) and its columns show them, so they load at once and a Studio table can sort by one. A
  scheduled run reads with sensitive values masked, since its values are shown to everyone who sees
  the type. The Smart Fields & Actions page shows each one's last run (values stored, failures) and next run;
  unpublishing drops its values.
- **Audited**: saving, deleting, publishing and unpublishing a module, every applied action function and
  every **Run now**.

Not built: filtering by a function's values, and function columns in exports.

## 19. Studio: no-code apps on the object model

- **The Studio tab** (InsightIQ, Explore; permission id `apps`, URL `/studio`): apps built without code on the object types, like Palantir's
  Workshop. An app is a grid of **widgets** (12 columns, rows of 40 px) that its builder drags and resizes
  (`react-grid-layout`, MIT): a **table** of an object set's last step (columns, sort, rows per page), a
  **filter** on one property of a type (a value from a list of its 50 most common values, a text search,
  or a number range) that narrows the widgets it targets on their step of that type, a **number** (a count, or a
  property's sum, average, minimum or maximum, over an object set), a **chart** (that value per group, a property or
  a date per day…year, as bars, a line, an area or a pie; `object_sets.aggregate_sql`, as AI Assist's charts) and
  **text**.
- **Saved like object sets**: in the object model's database (`prooflix_app`), private or shared, changed
  only by the owner or an admin, saves and deletes audited. The definition (`object_apps.AppDef`) holds
  layout and object sets only, no data and no code; references between widgets are checked on save.
- **The viewer's access**: every widget runs through `/api/ontology/apps/*` with the viewer's own access
  (types, row rules, links, masking); sensitive properties can't sort or fill a filter's list. The routes
  belong to the `apps` tab alone, so a user can be given apps without the Objects tab.

- **Metrics and drill-down** (§21): a number or a chart can use one of its type's metrics. Clicking a number, a bar
  (point, slice) or a row of a chart's table opens a side panel with the objects behind it, and **Open as an object
  set**.
- **Buttons**: a table can carry up to 8 of its type's actions and action functions (`actions`: api names, or
  `fn:<name>`), on every row; one that creates an object stands above the table. A button shows only to people who may
  run it, and opens the same form as on an object page. After it, every widget of the app reads again. In the editor the
  buttons show but don't run.
- **Details of the selected object** (`details`; on for new tables): a click on a row opens a panel beside the app with
  the object's properties, its linked objects (which open in the panel too, with a way back), its history and the
  table's buttons. These run through `/api/ontology/apps/object`, `/linked`, `/history`, `/action`, `/function` and
  `/restore`, so a user with only the Studio tab has them, with the viewer's own access to types, rows, sensitive
  properties and actions.

Not built yet: forms of a builder's own making (a button's form is its action's), filter values kept in the address.

## 20. Entity Guard (automations)

- **Where**: Act → **Entity Guard** in InsightIQ's side menu (`/entity-guard`; the Object Model tab's access, routes under
  `/api/ontology/automations`). Each guard belongs to its maker; users see their own, admins all.
- **Trigger, objects enter a set**: an object set (a type, filters, links followed, as in Object sets)
  checked on a cron schedule (UTC, every 5 minutes by default) and on **Check now**. A check lists the
  keys of the set's last step and compares them with the last check's (`prooflix_automation_member`):
  objects new in the set have *entered* it. The first check, and the first after the set changes, only
  takes note of the objects already there. Filters see what actions did (§22), so a change by a pipeline or by an action both make an object enter.
  An object that enters and leaves between two checks isn't seen; a set may hold up to 100,000 objects.
- **Other triggers** (`trigger.kind`), checked on the same schedule, the first check only taking note of how things are:
  - `leaves_set`: an object that was in the set at the last check and no longer is, also because its row is gone or an
    action deleted it. Nothing is run on an object that is gone; it is only told.
  - `changes`: an object of the set (in it now and at the last check) with another value in one of the **watched**
    properties (`watch`, up to 10; not sensitive ones, whose values would be kept), by a pipeline or an action. Their
    last values are kept in `prooflix_automation_mark`. What the guard's own action sets doesn't fire it again.
  - `threshold`: a number over the set (the count of objects or one of the type's metrics) that gets above, to at
    least, below or to at most a value. It fires when the line is crossed, not at every check past it, and again after
    the number has been back. It only notifies.
- **Notify**: an alert to Notifications channels (Settings & Management → Notifications; none chosen:
  all) through the alert engine, with the automation's name, its message and severity, how many objects
  entered and their titles. Sensitive values are never sent.
- **Run an action**: an action of the type or a published action function, with fixed values, on each
  object that entered (at most 100 per check). It runs **as the owner**, with the owner's access as it is
  when it runs: a disabled owner, one without the Object Model tab, or one who may no longer run the action
  makes the check fail. The edits are the owner's, with the reason naming the automation, and are audited
  as a person's.
- **Run on current objects** (`GET`/`POST /api/ontology/automations/{id}/current`): since the first check only takes
  note of what is there, a guard on objects that enter a set or change has a button that runs its action on the
  objects in its set now, as the owner, after confirming how many (refused when that number has changed since).
  Objects that have the action's values already are left alone; at most 100 are done at a time. It is recorded as a
  check and in the activity, sends no notification, and doesn't hide other changes from the next check.
- **Live**: due checks start within 5 seconds. While a guard is on, its screens count down to the next check, look
  again when it is due (every second until it is done; else every 5 seconds) and show it working, for at least a
  second; a new or finished check reloads the checks and the activity shown.
- **Recorded**: every check (`prooflix_automation_run`: objects in the set, entered, acted on, failures,
  the first objects' titles) on the automation's page; saving, deleting and each firing are audited
  (`automation_saved`, `automation_deleted`, `automation_fired`). Checks run one at a time on a worker
  thread (`object_automations.py`), started with the server's scheduler.

- **Activity** (`/entity-guard/activity`, and an **Activity** tab on each guard; `GET /api/ontology/automations/activity`):
  what guards of every type did, newest first, a page at a time, filtered by guard, kind, result, object type and
  dates: a row per object an action ran on (the values set, or an action function's first 20 changes, the reason,
  and why it failed), per object that entered, left or changed (with the values before and after) in a guard that only
  notifies, per line crossed, and per digest sent. Objects past a
  check's 100 are one row with their count; a check that found nothing new adds none. Users see their own guards',
  admins all. Kept in `prooflix_automation_activity` (sensitive values masked), also after the checks or the guard
  are deleted: what since deleted guards did is hidden until **Show deleted guards** is ticked and **Search** (which
  applies the filters) pressed (`deleted=false`), never erased; the first time, it is filled from the audit log, which
  has no failures and no objects of guards that only notify.

- **Insight digest** (trigger `digest`): on its schedule (daily at 07:00 UTC by default) the guard measures up to 5
  metrics of its set's type (§21; or the count of objects) over the set, in total and per segment (a property, or
  `Type.property` of an earlier step: the 50 largest), and compares them with its last digest, kept with that
  check (`prooflix_automation_run.objects`). Statistics, not the LLM, pick what stands out: a total or segment that
  moved by at least the threshold (20% by default; a segment of a count or sum weighed by its part of the total's
  move, so tiny segments don't), a segment that appeared or went, and for averages, ratios, minimums and maximums a
  segment far from the others (|z| ≥ 2). At most 8 findings, the largest first, each with the object set behind it
  (the segment and the metric's filters), which the guard's Checks screen opens in Object sets. **AI Assist** writes
  two or three sentences about them when the type is open to AI Assist and AI Assist is set up: only the digest's
  aggregates go to Claude (`object_assist.write_digest`), never objects; without it the digest is the statistics'
  lines. It goes to the guard's channels: the first digest always (today's values), later ones when something
  stands out, or always when asked. A digest runs no action. Changing its set, metrics or segment starts again from
  today's values; a new threshold or schedule doesn't.

Not built: a certain action being applied as a trigger of its own (`changes` sees what it changed), a
check right after an edit (the next scheduled check sees it), webhooks into Prooflix, writeback to
outside systems.

## 21. Metrics

A **metric** is a business measure with a name, defined once on its object type so every number agrees: Studio's
numbers and charts and AI Assist use it. It lives in the type's file (`metrics:`) and is edited in the wizard's
**Metrics** step, after Actions.

```yaml
metrics:
  - api_name: total_balance
    label: Total balance
    agg: sum            # count, count_distinct, sum, avg, min, max or ratio
    property: balance   # none for a count or a ratio
    format: currency    # number, currency or percent
    unit: ILS
  - api_name: big
    label: Big accounts
    agg: count
    filters: [{property: balance, op: gt, value: 20000}]   # only the objects that pass
  - api_name: big_share
    label: Big share
    agg: ratio
    numerator: big       # two other metrics of the type, not ratios
    denominator: accounts
    format: percent      # shown times 100
    decimals: 1
```

- **Checked**: names unique; a ratio divides two other non-ratio metrics; a count has no property, the others need
  one; properties exist and aren't sensitive (a metric shows its value to everyone with the type). The wizard's
  checks run each metric over every object and show its value, so a wrong formula shows before it is published.
- **SQL** (`object_sets.measure_sql`): `count(*)`, `count(DISTINCT col)` or `agg(TRY_CAST(col AS DOUBLE))`, with
  `FILTER (WHERE …)` for its filters; a ratio is `numerator / NULLIF(denominator, 0)`. It runs over the set's last
  step, per group when a chart groups, with the viewer's access.
- **Studio**: a number's or a chart's **Measure** lists the metrics of its last step's type, before the direct
  measures. A percent shows times 100 with its decimals; a unit follows the value.
- **Drill-down**: a number opens the objects its metric measures (its filters added to the set; a ratio: its
  numerator's), a chart's group adds the group's value too (`in` the value, `is empty` for "(empty)", a date
  group's range for day…year) on the step it groups by. **Open as an object set** opens that set in Object sets.
- **AI Assist**: `list_object_types` lists each type's metrics, and `aggregate_objects` takes `measure`.

## 22. Actions that create, delete and link, seen by every read

- **Kinds** (`kind` of an action; `edit` when left out):

  | Kind | What it does | Notes |
  |---|---|---|
  | `edit` | Sets properties of one object | Never the primary key |
  | `create` | Makes an object of the type | Its key is a parameter; a text key left out is generated (a number key must be given). A key in use, or once deleted, is refused (`409`) |
  | `delete` | Hides the object everywhere | The table's row stays; opening it says who deleted it and when (`410`), with **Restore** for whoever may run one of the type's delete actions |
  | `link`, `unlink` | Adds or hides a pair of a link kept in a table (`storage` table or computed) | The other object's key is asked. A link kept in a property is changed by an `edit` of that property |

- **Where it is kept**: beside the edits (`prooflix_edit`), as rows named `$object` and `$link:<link>`; the lake isn't
  written (principle 3). A created object shows until a pipeline adds a row with its key: from then on it is the
  table's, with the edits still laid over.
- **Every read sees it** (`object_changes.py`): the edits are attached inside the type's object view, so filters, sorting,
  links, counts, metrics, charts, object sets, exports, functions and guards all work on the edited, created and deleted
  objects. Before, edits were laid over an object only once it was read, and a filter missed them. The SQL shown for an
  object set (and opened in the SQL Editor) names only the tables, so there it returns the table's own rows.
- **Only changes are saved**: a form sends every value it shows, and those equal to what the object shows are not kept as
  edits, so the table's later updates to them still come through. The audit log names them (`unchanged`).
- **Fast search** holds the table's rows. Objects created by actions are searched beside the index and come first in the
  results; deleted ones are left out of the index's answer. A created object whose row has reached the index is found
  there. Past 10,000 deleted objects of a type, the tables are searched instead (the result says so).
- **Limits**: 20,000 objects created by actions per type. Action functions set properties only. AI Assist and the MCP
  server list and propose only `edit` actions, and a guard can't run a `create`.

## 23. Lineage

- **Where**: Model → **Lineage** (`/lineage`, the Object Model tab's access; `GET /api/ontology/lineage`, `lineage.py`).
  One graph: source table or topic → pipeline → table → pipeline → table → object type → function, guard, object set,
  Studio app. Choosing one leaves only what it is joined to, and lists what **a change reaches** and what it is **made
  from**, each opening its own page.
- **How an arrow is known**: a pipeline's tasks are code, so an arrow is *declared* (the task's `reads` and `writes` in
  its YAML, see [pipelines.md](pipelines.md)), *known* (Prooflix's own tasks: ingestion and computed links; the object
  model's definitions) or *inferred* from the task's parameters and names by the medallion convention. Inferred arrows
  are dashed: they can be wrong or missing, and declaring the tables replaces the guess.
- **Access**: types, guards, sets and apps the user may not see are left out and counted, so a change isn't taken for
  harmless because its users can't be seen. Schemas hidden from the Catalog are left out.

Not built: lineage column by column (a type lists the columns it reads), and of past runs.
