# The Object Model at 100 TB: design

Status: **phase A is built** (section 10), the rest is proposed. This document describes how InsightIQ's objects keep working when the tables behind
them grow past 100 TB, and when people and guards make millions of edits. It completes
[distributed-compute-design.md](distributed-compute-design.md) ("the compute design" below), which covers storage, pipelines and queries but leaves
large search indexes to "a separate design" (its section 9.3) and doesn't cover edits. How objects work today is in
[insightiq-ontology-design.md](insightiq-ontology-design.md).

## 1. Summary

**Objects are not stored in PostgreSQL, and won't be.** An object is a row of a Delta table, read through its type's definition.
PostgreSQL holds one row per property that someone edits. That split is right at any size. What has to change is how
objects are read, and where edits go when there are many.

1. **Look objects up by the key's real type**, on tables clustered by key, so a read opens one or a few files.
2. **Edits go to PostgreSQL first, then a Spark job folds them into Delta** edit tables beside the lake's own. PostgreSQL keeps only recent ones.
3. **Each type gets a size class.** Small types work exactly as today. Large types use Spark for whole-table work.
4. **Fast search is built by Spark**, in several shards, with only the fields that lists and search need.
5. **Not every table becomes searchable objects.** Customers and accounts are searched; their billions of transactions are reached through links.

### Goals

| # | Goal | Target to prove |
|---|---|---|
| G1 | Open an object, whatever the table's size | 95% under 1 second |
| G2 | One page of an object's links | 95% under 2 seconds |
| G3 | An edit is visible everywhere in the object model at once | The next read |
| G4 | No edit is ever lost or applied twice, also when a job or the server dies | Crash tests, section 4.6 |
| G5 | Memory in the server doesn't grow with the number of objects or of all edits ever made | At most 100,000 recent edits held per type |
| G6 | One laptop still runs everything, without Spark for reads | Today's tests pass unchanged |

**Not goals:** writing edits into source tables, answers in under a second over whole 100 TB tables, several active Prooflix servers, and
sending edits back to the source databases.

## 2. What breaks today

"Today" in this section is before phase A, which changed the first two rows.

| Part | Today | At 100 TB |
|---|---|---|
| Object page, links | `by_value_sql` compares `CAST(key AS VARCHAR)` with a text (`ontology.py`) | No file can be skipped: the key column of the whole table is read |
| Every request | Opens a view for every table and replays each Delta log (`api/sql.py`, `delta_log.py`) | Grows with tables and files |
| Filters, counts, metrics, charts, sets | DuckDB in the server, 30 seconds (`QUERY_TIMEOUT_S`) | Times out |
| Publishing | Checks read the whole table, and both tables of a link (`ontology.check`) | Times out, so the type can't be published |
| Fast search | One job, through DuckDB, into one shard, with every property that isn't sensitive (`search_index.py`) | Days to build; a shard can't hold more than about 2.1 billion documents |
| Edits | All edits of a type are read into memory again after each new one (`object_changes.attach`) | Grows with every edit ever made |
| Created objects | At most 20,000 per type (`MAX_CREATED`) | A hard stop |
| Guards, scheduled functions | At most 100,000 objects, with a PostgreSQL row for each | A hard stop |

### Measured

On 2 January 2027, on one Mac (15 cores, 48 GB) with DuckDB, on `tenant1-high`'s `silver.transactions`: 398,057,504 rows, 11.2 GB, 93 files. The
clustered copy was sorted by `account_id`. Times are the median of three runs after a first one, so the files were already in memory.

**Finding the 4 transactions of one account**

| Table | Key compared as text (today) | Key compared by its real type |
|---|---|---|
| As it is | 0.45 s | 0.085 s |
| Clustered by `account_id` | 0.54 s | **0.018 s** |

Clustering helps only with the real type. With the text comparison it changes nothing, because no file or row group can be skipped.

**Holding a type's edits in the server's memory** (one edited property per object, without the time to read them from PostgreSQL)

| Edits | Time to prepare | Memory |
|---|---|---|
| 100,000 | 0.03 s | 36 MB |
| 1,000,000 | 0.5 s | 347 MB |
| 5,000,000 | 4 s | 1.7 GB |

**Laying 1 million edits over the table**

| Query | Without edits | With edits |
|---|---|---|
| Count all 398 million rows by type | 0.12 s | 1.2 s |
| One account's rows, clustered | 0.018 s | 0.029 s |

So edits cost little when one object is read, and about ten times more when everything is.

**What this doesn't show:** storage over a network, files that aren't in memory, or 200,000 files. Section 10 has those tests.

## 3. Decisions

| # | Decision | Instead of | Why |
|---|---|---|---|
| O1 | Objects stay rows of Delta tables | Copying all objects into PostgreSQL or a key-value database | A second copy of 100 TB to pay for, load and keep equal. Reconsidered only if G1 fails (section 11) |
| O2 | New edits are written to PostgreSQL | Writing each edit straight to Delta | An edit must be saved and visible at once. Delta commits are slow, one small file each, and compete with each other |
| O3 | Older edits are folded into **their own** Delta tables | Updating the silver table | Silver is rebuilt from bronze, which would erase the edits, and "what did the source say?" would have no answer |
| O4 | Spark does the folding, as a platform task | The server writing Delta | Principles 1 and 3: Spark is the lake's only writer |
| O5 | A size class per type, shown to the user | Choosing an engine silently | Same rule as D6 of the compute design |
| O6 | The index holds what lists and search show | Every property of every object | The object page reads the rest from Delta, by key |

```mermaid
flowchart LR
    U[Person, guard or function] -->|action| PG[("PostgreSQL<br/>recent edits")]
    PG -->|"fold, every hour"| ED[("Delta<br/>edit tables")]
    SRC[("Delta<br/>source table")] --> V{{Object view}}
    ED --> V
    PG --> V
    V --> O[Object page, links]
    V --> SP[Spark: checks, metrics, index]
    SP --> OS[(OpenSearch)]
    PG -->|"edited values"| OS
    OS --> L[Lists and search]
```

## 4. Edits

### 4.1 Three layers, newest wins

An object's value comes from the first of these that has one:

1. **Recent edits** in PostgreSQL (`prooflix_edit`, as today).
2. **Folded edits** in Delta.
3. **The source table.**

Created and deleted objects, and linked pairs, are rows in the same layers, as they are now.

### 4.2 The Delta tables

Two per object type, in a schema of their own in the type's catalog, for example `tenant1.prooflix_objects`:

| Table | Rows | Used for |
|---|---|---|
| `<type>_edits` | One per edited object: `key` (the key's real type), `state` (`edited`, `created`, `deleted`), `properties` (a map from property to its value as JSON), `last_edit` | Every read. Clustered by `key` |
| `<type>_edit_log` | One per edit: today's `prooflix_edit` columns | An object's History. Clustered by `key`; only added to |

Linked pairs go to `<type>_links`, with the link, both keys, and whether they are linked.

A map, not a column per property, so publishing a type with other properties never changes the table. A property that was removed and comes back finds its
edits again, as today.

**Which workspace.** Edits are kept today under the workspace's folder path. Two workspaces can share a catalog, and a folder can move, so each
workspace first gets a permanent id in PostgreSQL. Table names carry a short form of it, and existing edits are moved to it once.

### 4.3 Folding

A new platform task, `prooflix.tasks.edit_fold:run`, runs every hour, and sooner when a type has more than 50,000 recent edits. One type is folded by one
run at a time.

1. **Choose a limit:** the newest edit id such that every edit up to it has certainly been committed.
2. **Add to the log:** `MERGE` by edit id, adding only the ids that aren't there.
3. **Update the edits:** reduce the batch to one row per object, then `MERGE` by key. An edit applies only when its id is higher than the row's `last_edit`.
4. **Publish the result:** in one PostgreSQL transaction, save the limit and the Delta versions of the tables.
5. **Clean up later:** delete edits below the limit from PostgreSQL after 24 hours, once the log is confirmed to hold them.

Step 1 matters because PostgreSQL gives out ids before it commits: edit 10 can appear after edit 11. The server's cache of edits had the same gap: it remembers the
highest id it has seen, so an edit that committed late stayed unseen until the type's next edit. **Built in phase A:** edits are saved one after another in a workspace,
under a PostgreSQL advisory lock held until the commit (`OntologyStore.apply_edit`), so the newest id someone can read never has a missing one below it. Readers take
no lock, so the fold simply reads the newest id. A test with eight connections saving at once fails without the lock.

Step 3 reduces the batch first because [`MERGE` can fail](https://docs.delta.io/delta-update/) when several source rows match one target row.

### 4.4 Reading

A read takes the limit and versions of step 4, opens the Delta edits **at that version or a newer one**, and lays PostgreSQL's edits above the limit over them.

- **A fold that died between steps 3 and 4** leaves Delta ahead of the limit. The same edits are then laid over themselves, which changes nothing.
- **A read that started before a fold ended** still finds its edits in PostgreSQL, because they stay there for 24 hours.
- **PostgreSQL down:** reads show the last known state with the warning they have today, and actions are refused.

### 4.5 Limits

| Recent edits of one type | What happens |
|---|---|
| Over 50,000 | A fold starts |
| Over 100,000 | An alert: folding can't keep up, or fails |
| Over 1,000,000 | New actions on the type are refused, with the reason |

The 20,000 limit on created objects is removed: folded ones cost nothing in the server. Without Spark running, edits stay in PostgreSQL as today, up to the same limits.

**One more fix, needed at any size.** The action form sends every field it shows, and each is saved as an edit, also when it didn't change. Changing an account's type in a
form that shows its balance fixes the balance too, and later pipeline updates to it stay hidden. **Built in phase A:** the server saves only the values that differ from
what the object shows, for actions and action functions. An action that changes nothing is still in the audit log, which also names the values left as they were.

### 4.6 Tests that must pass

- Kill the fold after each of its steps and run it again: every edit is in the log once, and every object reads the same as from PostgreSQL alone.
- Save edits from 20 connections during 1,000 folds: none missing, none twice.
- Rebuild silver from bronze: every edit still shows.
- Compare a type read from PostgreSQL alone with one read after folding: same rows, same hash, for edited, created, deleted and linked objects.

## 5. Reading objects

### 5.1 Size classes

| Class | When | Whole-table work | Lists and search |
|---|---|---|---|
| **Small** | Source table up to `PROOFLIX_SQL_LOCAL_MAX_GB` (50 by default, from the compute design) | DuckDB, as today | DuckDB or Fast search |
| **Large** | Above it | Spark | Fast search |
| **Linked only** | Chosen by the builder, and suggested for large tables of events | Spark | None: reached by key or through a link |

The class is shown in the wizard and on the type. Object pages and links use DuckDB in all three, because they read few files.

**Why "linked only" exists.** The measured table takes about 28 bytes a row, so 100 TB of rows like it would be about 3.5 trillion transactions. No search index should hold
those, and nobody searches them by name. People find an account, then look at its transactions.

### 5.2 By key: object pages and links

- **The key is compared by its real type.** The server converts the text from the address with the key's type; a text that doesn't fit gives "not found".
- **Files are chosen before DuckDB opens them.** `delta_log.py` keeps each file's smallest and largest values from the Delta log, in memory per table version,
  and passes only the files that can hold the key. Only the tables a request names are opened.
- **Large types need clustering** by key, and a link's target by the linking property: transactions by `account_id`. Liquid clustering takes
  [up to four columns, with statistics](https://docs.delta.io/delta-clustering/). The wizard checks it, and shows the statement to add to the pipeline. Prooflix doesn't change the table itself.
- **Latest row per key** (`latest_by`) still works by key. For whole-table work on a large type it sorts everything, so the wizard asks for a silver table with one row per key instead.
- **Links are paged and their count is capped** ("more than 10,000"), so an account with 50 million transactions opens as fast as any other.

### 5.3 Over many objects: sets, metrics, charts, exports

Large types use the compute design's query worker (its section 9.2): the request answers `202`, the screen shows progress, and it can be stopped.

- **Two dialects from one definition.** Prooflix writes this SQL itself, so nothing is translated: `object_view`, `object_sets` and the metrics get a Spark form beside
  DuckDB's. Spark 4.0 has `try_cast`, but its [documented `SELECT`](https://spark.apache.org/docs/4.0.0/sql-ref-syntax-qry-select.html) has no `QUALIFY`, so "latest per key" becomes a
  subquery. The same tests run on both and must give the same rows.
- **Prepared metrics.** A metric can be marked *prepared*: a pipeline task computes it, in total and by chosen properties, after the table changes. Screens show it at once, with its time.
- **Results are kept** by definition, table versions, last edit and what the viewer may see, so a shared dashboard computes once.
- **Edits are joined only when a query uses an edited property**, or when objects were created or deleted. Section 2 shows why.

Access and masking stay where they are, in the server. The query worker gets SQL with sensitive columns already left out for that viewer.

## 6. Publishing

Checks on a large type take minutes, so publishing becomes a run instead of one request:

1. The quick checks (columns, names, access, clustering) answer at once, as today.
2. **Publish** answers `202` and starts the key, cast and link checks on Spark. The draft is locked and shows *Checking*.
3. When they pass, the definition is published by the same code as today. When one blocks, the draft stays, with the reason.

If the table changed during the checks, the result names the version it checked; it isn't an error. Wizard steps before that work on a sample, and say so.
Uniqueness of the key is always checked on the whole table: an estimate can't prove it.

Publishing again without changing the source, rows, key, casts or links (a new action, say) skips the Spark checks.

## 7. Fast search

### 7.1 What is indexed

The key, the title, the searchable properties, and up to eight properties chosen for lists. Sensitive ones never, as today. The object page reads the rest from Delta.

### 7.2 Building

- **Full build:** a platform task, `prooflix.tasks.object_index:run`, reads the object view on Spark and writes to a new index. The alias moves only when the count matches (principle 18). The
  connector is [opensearch-hadoop](https://github.com/opensearch-project/opensearch-hadoop), Apache 2.0, whose 2.0.0 release supports Spark 4 and Scala 2.13.
- **Shards:** chosen at each full build from the expected size, aiming for the [10 to 30 GB](https://opensearch.org/blog/optimize-opensearch-index-shard-size/) recommended for search.
- **Updates:** changed keys still come from the Delta log's added and removed files. Above 1 million changed keys, Spark updates them instead of rebuilding everything.
- **Access:** the worker gets an OpenSearch user that can write only Prooflix's indexes, as a connection (principle 6).

At today's measured 40,000 objects a second, 10 billion objects would take about 3 days. How much faster Spark is depends on the OpenSearch cluster, so it is measured before a target is set.

### 7.3 Edited values become searchable

Today, search matches the table's value and shows the edited one. An action will also update the object's document. If OpenSearch is down, the key is queued in PostgreSQL and
updated later. An index build reads edits through the object view, then applies those made while it ran, before the alias moves.

## 8. Guards and scheduled functions

**Guards.** Up to 100,000 objects they work as now. Above that, on a large type:

- A check reads only the **keys that changed** since the last one: from the Delta log, and from edits.
- The objects in the set are kept in a Delta table instead of PostgreSQL rows.
- A check still acts on at most 100 objects. A guard that catches millions is a pipeline, and the wizard says so.

**Scheduled functions** keep their limit of 100,000 objects. They run Python once per batch of 100 objects, which is the wrong tool for more. Above it, the message
points to a pipeline that writes the value as a column.

## 9. Security and operations

- **Edits become readable in the lake.** They hold names, reasons and possibly sensitive values. The `prooflix_objects` schema is hidden from the Catalog and the SQL Editor for
  everyone but admins, and the server enforces it. Sensitive properties aren't encrypted in Delta, as they aren't in the source table.
- **The lake now holds data that can't be rebuilt.** Edit tables need a backup, like PostgreSQL. The Catalog's **Drop schema** refuses this schema, and it is left out of any "rebuild from source".
- **Every writer uses the same log store** (section 4.2 of the compute design). Without it, two folds on a shared folder could lose edits.
- **The audit log stays in PostgreSQL.**
- **Shown to admins:** recent edits per type, the last fold and its length, index delay, and types that outgrew their class.

**Principles to change with the code:** 3 (folded edits are Delta tables written by Spark; source tables are still never changed) and 2 (two more platform tasks).

## 10. Phases

Each can be used alone, and ends with a test that can fail.

| Phase | Builds | Needs | Done when |
|---|---|---|---|
| **A. Lookups and small fixes** (built) | Real key types, choosing files from the log, unchanged values skipped, the lock for late edits | Nothing | On the 398 million rows, clustered, a lookup takes under 50 ms; a test shows that only files that can hold the key are opened |
| **B. Folding** | Workspace ids, the Delta edit tables, `edit_fold`, reading three layers | A | All tests of section 4.6; 5 million edits with under 50 MB of them in the server |
| **C. Size classes and publishing** | Classes, Spark checks, publishing as a run | Compute phase 1 (built) | A type on a 1 TB table is published, and a repeated key is found |
| **D. Large indexes** | `object_index`, shards, edited values in search | B, C | 1 billion objects are indexed with the right count; an edited value is found by the next search |
| **E. Sets and metrics on Spark** | The second dialect, prepared metrics | B, compute phase 5 | The same sets give the same rows on both engines |
| **F. Guards on changes** | Changed keys, members in Delta | B, E | A guard on 1 billion objects checks 1 million changed ones without reading the rest |

**Next is B**, because edits only accumulate.

### Phase A: what is built

Measured like section 2, through the server's own code, with the files in memory:

| On 398 million transactions | Before | Now | Now, clustered by `account_id` |
|---|---|---|---|
| Opening the tables, for each request | 77 ms | 26 ms (12 tables) | 7 ms (2 tables) |
| One transaction by its key | 493 ms | 70 ms | **10 ms** |
| The transactions of one account | 449 ms | 70 ms | **10 ms** |
| Files opened | 93 of 93 | 26 or 27 of 93 | 1 of 20 |

- `delta_log.snapshot` keeps a table's file list until its log changes, and `Snapshot.may_hold` picks files for whole numbers and text. Other types are compared by
  their real type, but all files stay in: the log rounds or cuts their bounds.
- `_Engine.lookup` reads the whole table when a file left out could matter: a link's property when the type has `latest_by`, objects created by actions, or edits of that
  property. Lookups by key always choose files.
- **Not built:** links through a link table still compare text over the whole target, and the wizard's clustering check and capped link counts (section 5.2) are left.

**To measure first**

1. A lookup with 200,000 files in the Delta log: how long the first read takes, and how much memory the file list needs.
2. A lookup on the real shared folder, with nothing in memory.
3. Index speed from Spark with 1, 3 and 6 OpenSearch data nodes.
4. How long folding 50,000 edits takes, including the worker's start.

## 11. Risks

| Risk | Answer |
|---|---|
| Lookups over network storage miss G1 | Measured before C. Then: smaller files for that table, a local cache of file footers, or a key-value copy of the types that need it |
| A bug in folding loses edits | Edits stay in PostgreSQL for 24 hours after they are confirmed in the log, and the log can rebuild the edits table |
| The two SQL dialects drift apart | The same tests on both, in every change |
| A source table can't be clustered by both its key and its links | Up to four columns, but each one added makes the others less exact. Measure; for a linked-only type, the link's property comes first |
| Edits hide newer source values forever | That is today's rule. See the first question below |
| More to operate | Small types and local mode stay as they are |

## 12. Decisions needed

| Question | Assumed here | What it changes |
|---|---|---|
| When the source later changes an edited property, which value wins? | The edit, as today | "The newest wins" needs a time of change per row, and a setting per property |
| How many objects will people really search? | Hundreds of millions, not billions | The size of the OpenSearch cluster |
| How many edits a day, by people and by guards? | Up to 1 million | How often to fold |
| May pipelines use edited values, for gold tables? | Yes, by reading the edit tables through a helper | Whether that helper is part of phase B |
| How long is edit history kept? | For ever | Storage, and the right to have personal data erased |
| Is a minute's wait acceptable for a set or metric on a large type? | Yes, with prepared metrics for dashboards | Whether Trino is worth considering (the compute design's D5) |
