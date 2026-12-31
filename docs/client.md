# Client

Prooflix has five single-page React apps: the **portal** (`products/portal/client`, at `/`),
**IngestIQ** (`products/ingestiq/client`, at `/ingestiq/`: Pipelines, Ingestion, Workspace,
SQL Editor, Catalog, Exports, Alerts), **InsightIQ**
(`products/insightiq/client`, at `/insightiq/`: Object Model and Objects) and **Settings & Management**
(`products/settings/client`, at `/settings/`: System, Users, AI Assist settings; dev server
port 5176) and **Monitoring** (`products/monitoring/client`, at `/monitoring/`: the Kubernetes tab; dev server
port 5177). The screens below are described
together; each belongs to the product that has its tab. Their look and frame come from the
shared package `packages/ui` (`@prooflix/ui`), which every product uses (principle 25):

| `@prooflix/ui` | What it holds |
|---|---|
| `styles.css` | theme tokens (light and dark), the main button colour (`button`), status colours, chart colours (`chart-cpu`, `chart-memory`), radius, base styles |
| `components/ui/*` | shadcn/ui primitives: alert, badge, button (with `loading`: a spinner in place of its icons, not clickable, while work goes on), card, input, label, separator, skeleton, table, tabs, textarea |
| `components/icon-tile`, `components/theme-toggle` | menu icon tiles; the light/dark switch (`setTheme`) |
| `layout/product-shell` | the frame of every product: top bar (logo, product name, actions), grouped side menu, theme switch |
| `lib/products` | the products (`PRODUCTS`): name, path, colour |
| `lib/utils`, `lib/api-error` | `cn`; `ApiError` and `errorMessages` |
| `auth/*` | sign-in for every product: `api` (status, sign in and out, password, `goToSignIn`), `login-page`, `user-menu`, `password-rules` |
| `layout/product-switcher` | the products menu in the top bar (the portal and the products the user can open) |
| `components/error-message` | a plain error alert for shared screens (sign-in) |
| `components/product-icon` | each product's gradient icon (portal tiles, switcher, top bar) |
| `components/resize-divider`, `lib/use-fill-height`, `lib/format`, `lib/dom-guard` | panel dividers, panels that fill the window, date and duration formats, the page-translation guard |
| `app/product-app` | the root route of IngestIQ, InsightIQ and Settings (a product with no tabs yet gets its frame and a coming soon note): sign-in check, `ProductShell` with the user's tabs, search, AI Assist panel, user menu, product switcher |
| `app/screens` | every product's tabs (`SCREENS`) and menu groups (`GROUPS`): one list for the menus, the Users tab and links between products |
| `app/sections` | the current product's tabs for shared screens (`useCurrentSection`, `useScreens` for links to any product, `useTabs`) |
| `app/command-palette` | Ctrl/Cmd+K: pages and common actions; each product adds its own commands (`lib/commands.ts`) |
| `app/error-alert`, `app/page-header`, `app/request` | errors offered to AI Assist, the page title with its tab tile, the API helper (`request`, `UNAUTHORIZED_EVENT`) |
| `app/data-chart` | `DataChart`: grouped values as a bar, horizontal bar, stacked bar, line, area, pie or donut chart, drawn with Apache ECharts (Apache-2.0, free for commercial use; only the parts used, in `app/echarts.ts`, loaded the first time a chart shows). Animated, tooltips, a clickable legend, zoom for long series, a kind switcher (the chart morphs), a table of the numbers and a PNG download; colors `--chart-1`…`--chart-8`, light and dark. AI Assist's charts in InsightIQ |
| `ai-assist/*` | the AI Assist panel on every screen (`dock`), its icon and API (status, ask, settings fix) |
| `assets/*` | the Prooflix logos |

A product's `index.css` imports Tailwind, then `@prooflix/ui/styles.css`, and adds a
`@source` for the package. Add new shadcn components to the package (its
`components.json`), not to a product.

| Concern | Choice |
|---|---|
| Build tool | Vite 6 |
| Language | TypeScript (strict) |
| Framework | React 19 |
| UI components | shadcn/ui ("new-york" style) on Radix UI primitives |
| Styling | Tailwind CSS v4 with shadcn theme tokens (light and dark) |
| Routing | React Router 7 |
| Server state | TanStack Query 5 (caching, polling, mutations) |
| Icons | lucide-react |

## Folder structure

```text
client/
├── index.html               sets the theme before first paint; translate="no"
├── vite.config.ts           @ alias, /api proxy to 127.0.0.1:8000
└── src/
    ├── main.tsx             installs the DOM guard, QueryClientProvider + RouterProvider
    ├── router.tsx           route table
    ├── index.css            Tailwind and @prooflix/ui/styles.css imports
    ├── lib/
    │   ├── api.ts           fetch wrapper, ApiError, query and mutation hooks
    │   ├── types.ts         TypeScript mirror of the server schemas
    │   ├── commands.ts      the product's search commands (pipelines, jobs, runs)
    │   ├── schedule.ts      trigger presets <-> cron, cron descriptions
    │   ├── sql-names.ts     table names in the workspace
    │   ├── run-search.ts    search in the runs list
    │   └── utils.ts, use-pagination.ts
    ├── components/
    │   ├── pipeline-graph.tsx      DAG view (layered layout, SVG edges)
    │   ├── yaml-editor.tsx         YAML editor with Validate / Save
    │   ├── trigger-card.tsx        a pipeline's schedule: show, pause, edit (presets or cron)
    │   ├── pipeline-api-panel.tsx  a pipeline's API tab: the trigger API's calls and pipelines tokens
    │   ├── run-button.tsx, run-pipeline-form.tsx   Run split button, Run with parameters panel (or a flow's, `startWith`)
    │   ├── flow-ingestion.tsx, flow-editor.tsx, flow-fields.tsx   Ingestion's Flow method: the flows, the editor, its fields
    │   ├── step-panel.tsx, pipeline-step-panel.tsx   a pipeline's step: name, place; one that runs another pipeline
    │   ├── ingest-step-panel.tsx      a pipeline's ingestion step: add, change its method, remove
    │   ├── running-badge.tsx       "running" badge for pipelines with a run going
    │   ├── task-code-view.tsx      the code a selected task runs
    │   ├── runs-table.tsx          run list table
    │   ├── run-output.tsx          every task's printout, live
    │   ├── task-run-panel.tsx      one task's status, error and printout
    │   ├── run-tree-view.tsx       nested run → task → sub-run hierarchy
    │   ├── import-workspace-panel.tsx  upload a folder as a new workspace
    │   ├── new-workspace-panel.tsx, switch-workspace-panel.tsx, folder-picker.tsx
    │   └── ...                     status-badge, pager, ...
    └── pages/
        ├── pipelines-page.tsx        /pipelines (pipelines + all runs)
        ├── new-pipeline-page.tsx     /pipelines/new (Name = the YAML's name:; the id follows it until typed)
        ├── pipeline-detail-page.tsx  /pipelines/:pipelineId
        ├── ingestion-page.tsx        /ingestion (method choice; database: connections, jobs; shared folder)
        ├── runs-page.tsx             /runs
        ├── run-detail-page.tsx       /runs/:runId
        ├── workspace-page.tsx        /workspace
        └── system-page.tsx           /system (system parameters)
```

InsightIQ (`products/insightiq/client/src`) is the Object Model, an ontology ([design](insightiq-ontology-design.md)). The
name people see is **Object Model**; routes, files, the tab id and the API keep `ontology`:

```text
src/
├── router.tsx                    ProductApp + the routes below (basename /insightiq)
├── lib/api.ts, types.ts          /api/ontology hooks and types
├── lib/commands.ts               search: New object type, each published type
│   pages/sets-page.tsx           /objects/sets, /objects/sets/:id: object sets and exports
│   pages/functions-page.tsx      /functions (Act → Smart Fields & Actions): functions on objects (create, edit, publish, test runs)
│   pages/proposals-page.tsx      /objects/proposals: actions AI apps proposed over MCP
│   pages/connect-page.tsx        /objects/connect: connect an AI app (MCP address, personal tokens)
├── components/guard-activity.tsx /entity-guard/activity and each guard's Activity tab: what guards did
├── components/ontology-ui.tsx    LayerBadge, TypeAvatar, CheckList, a first draft from a table
└── pages/
    ├── ontology-page.tsx         /ontology: the types as a graph or a list, with details; or every type's metrics in a table
    ├── ontology-wizard-page.tsx  /ontology/new, /ontology/:name: the wizard
    └── objects-page.tsx          /objects (search), /objects/:type/:pk (an object and its links)
```

| Screen | What it shows |
|---|---|
| **Object Model** | The workspace's object types (published, and drafts with a dashed border) as a graph of cards and labelled link arrows, a list, or **Metrics**: every type's metrics in one table (type, label, name, formula in words, how it shows, and its state: published, new, edited or removed in the type's draft); a row opens the type's wizard on its Metrics step. The side panel shows the selected type (source, row rules, key, title, properties, links, layer) with **Edit in the wizard**, **Open in Objects** and **Unpublish** / **Discard the draft**; for a type with Fast search, its index (ready, building with progress, out of date or failed, documents, Delta version) with **Update** (its table's new changes; from scratch only where it must), **Rebuild from scratch…** in the menu beside it (asks first) and **Cancel**; **Update all fast search** in the header applies each indexed type's new table changes (building from scratch only where it must), and its menu has **Rebuild all from scratch…** (asks first). **Suggested links** (dashed grey arrows marked ✦, and a list under the graph) come from columns named like another type's key (`Account.customer_id` → Customer's key `customer_id`: Customer **accounts** → Account, one to many); **Add link** puts it in the type's draft and opens the wizard on its Links step (`?step=links`) to check and publish it. The wizard's **Metrics** step (after Actions) lists the type's metrics in a table (label and name, formula in words, how it shows, and its value over every object) with **Run**, **Edit** and **Delete** on each row. **Run** calculates the metric's value over every object now and shows it with when it ran and how long it took; **Run all** runs each in turn, and the form's own **Run** tries the metric as edited, before it is saved. **+ Count**, **+ Sum** and **+ Ratio** open a new metric's form; **Edit** opens one's form under its row (label, name, description, a count, distinct count, sum, average, minimum or maximum of a property, or a ratio of two metrics, filters on the objects counted, and how it shows: a number, money or a percent; decimals; unit). The form's own **Save metric** / **Add metric** (on when something changed and the metric is complete, with a unique name) and **Delete** (after a confirmation that names ratios using it) save the type's draft at once; renaming a metric updates the ratios over it. A metric is used once the type is published. **Act** in the side menu (Smart Fields & Actions and Entity Guard, with the Object Model's access; their old `/ontology/functions`, `/ontology/entity-guard` and `/ontology/automations` addresses lead there). **Smart Fields & Actions** (`/functions`; the code calls them functions: smart fields are read functions, actions are action functions) lists the workspace's `functions/*.py` modules: each one's state (not published, published, changed, file removed), its functions (read or action, on which type, who may run it), its code (the file and the published version), **Publish** / **Unpublish** and a **Test run** of the file on one object (admins). Admins also create modules (**New module**: a file name and a type for the starter function), **Edit** the code in place (Tab indents, Ctrl/⌘ S saves; Publish waits until it's saved) and **Delete** a file (a published one is unpublished first, after a confirmation that says so). A scheduled read function shows its cron schedule, its last run (values stored, failures) and next run, and **Run now** (admins). **Entity Guard** (`/entity-guard`): a table of the user's guards (an admin's: all, with owners): each one's last result, how many objects its action was applied to (in total, which opens its activity, and at the last check; — when it runs no action), when it was checked and is checked next, with a **Check now** icon (it spins while the check runs) and a **Settings** icon on its row. Beside the list, **Activity** (`/entity-guard/activity`) shows what every guard did, newest first: each object an action ran on (a link, the values it set, the reason, and why it failed), each object that entered, left or changed (the values before and after) in a guard that only notifies, each line crossed, and each digest sent, filtered by guard, kind, result, object type and dates. Each guard has its own screens: **Checks** (`/entity-guard/3`, what opens), **Activity** (`/entity-guard/3/activity`, the same list for this guard) and **Settings** (`/entity-guard/3/settings`), under a header with its owner, schedule, last and next check, **Check now** and **Delete**; **New guard** opens `/entity-guard/new` (the old `?id=` addresses lead to the guard's screen). Checks lists its checks, newest first, a page at a time (rows per page, first, previous, next and last page; the first page follows new checks; the card fits the window, its list scrolling under its header), with a refresh button, a tick box on each check (and one for the page) to **Delete** the ticked ones, and **Delete all** (each after a confirmation; with no check left, the next one starts again) (objects in the set, entered, acted on, failures, the entered objects' titles). A guard follows one of five things: **Objects enter a set**, **Objects leave a set**, **Objects change** (tick up to 10 properties to **Watch**), **A number crosses a line** (the count or a metric over the set, getting above, to at least, below or to at most a value; it only notifies) or an **Insight digest**; the list marks all but the first. The digest's settings are its objects (a set, as in Studio), up to 5 **Metrics** (the type's, or the count of objects), **Per segment** (a property, or one of an earlier step's type), **Stands out from a change of** (percent), **AI Assist writes a short summary** (types open to AI Assist), **Send it even when nothing stands out**, **Send** (cron, UTC; daily at 07:00 by default) and **Send it to** (channels, severity, message); its Checks show each digest (headline, AI summary, what stood out with **objects** links to Object sets, today's values), and the list marks it **digest**. Its settings: name, description, on/off, **When objects enter** (a set built as in Studio: a type, filters, **Search around**) and how often it is checked (cron, UTC), **Notify** (channels, none ticked meaning all; severity; message) and **Run an action on each object** (an action of the type or an action function the user may run, its values and a reason). |
| **Lineage** | `/lineage` (under Model, with the Object Model's access): source tables, pipelines, tables, object types and the functions, guards, object sets and Studio apps on them, as one graph from left to right. **Find** one or click it (it goes in the address, `?at=`): the graph keeps only what it is joined to (a tick box shows the rest, dimmed), and the side panel lists what **a change reaches** and what it is **made from**, with **Open**. Dashed arrows are guesses from a task's names; buttons hide a kind; what the user may not see is counted. |
| **Wizard** | Seven steps, each checked against the data as you type (red blocks **Next**, amber is a warning, blue is information), with a live preview object, and the draft saved at every **Next**. **Source**: any table of the catalog, filtered by layer (bronze, silver, gold); choosing one makes a full first draft (every column a property, a guessed key, title and sensitive columns). **Identity**: name, plural, description, key, title and the row rules (a filter, with one-click examples made from the table's own columns; the newest row per key, with suggested ordering columns) and what they do (rows, distinct, duplicate and empty keys, before and after). **Properties**: names, descriptions, casts, units, searchable, sensitive; add or leave out columns. **Links**: suggested links as one-click chips; target, cardinality, names both ways, how it is stored (a property on each side, a link table, or computed with Spark SQL and a schedule), the properties to join on, and the match rate and cardinality found. **Actions**: controlled changes, with **What it does**: set some properties (with optional choices) of one object, create an object, delete one, or link or unlink two over a link table; with who may run it and whether a reason is asked. **Access**: who sees the type and who sees its sensitive properties (admins, every signed-in user, or named users; bronze types start with admins only), with **View as user** on the preview. **Review & publish**: the changes against the published version, every check on the whole table, the **Fast search** switch (an OpenSearch index; a warning for tables over 10 million rows), **Publish**. Next, Save draft and Publish show a spinner while checks run or the draft saves. |
| **Objects** | One search box over every published type, results grouped by type (a type's facet shows up to 50); indexed types answer from their index (marked **fast search**, typo tolerant) and an autocomplete list opens under the box. An object page shows the title, key, layer and table, then **Properties** (with descriptions and units) and **Links** (both ways, with counts; choosing one lists the linked objects, which open their own page). Sensitive properties show as `••••` to everyone but admins and the people the type's access names; types a user may not see don't appear at all. The actions a user may run are buttons on the object page: a dialog asks for their values and a reason, and the changed properties show **edited** (who, when, which action). One that deletes hides the object everywhere: its page then says who deleted it and offers **Restore it** to whoever may delete. One that creates is a button above the results once its type is chosen. **History** lists the actions applied, newest first. On the Objects and Object sets screens, the Object Model page, Studio (its list and an app) and Entity Guard (its list and a guard), the **AI Assist** panel answers questions about objects (types an admin opened to AI Assist), with links to the objects it names and proposed actions as cards with **Apply** and **Dismiss**; sensitive values are never sent. Its numbers can be checked: a number taken from a query carries a chip (`Q1`) that opens the objects behind it in Object sets, and **How this was found** under the answer lists each query in words (the set, what it measured) with **See the objects**. Under a chart, **See the objects**, **Save to Studio** (a private Studio app with that chart, opened in the editor; users with the Studio tab) and a click on a bar opens that group's objects. Object sets opened this way (`/objects/sets` with a set) run it at once. **Connect an AI app** (when an admin turned on `PROOFLIX_MCP`) gives the MCP server's address, creates personal tokens (shown once, with Claude Code's command and a JSON configuration to paste), lists them with their last use and revokes them (admins see everyone's). **Proposals** lists the actions those apps proposed, with **Apply** and **Dismiss**. Object pages show the type's **Smart fields** (read functions' values) and a button per action function the user may run: a dialog with its parameters and a reason, **Preview** (the changes it would make) and **Apply**. Search results and object sets' results have **Smart fields** (when the type has read functions giving a number, text or yes/no): ticked ones show as columns (ƒ), computed for the rows on screen with the user's access, or the stored values of a scheduled one (🕒). |
| **Object sets** | `/objects/sets` (the **Object sets** switch on the Objects page): start from a type, add filters (is, contains, >, ≥, <, ≤, is one of, has a value, is empty), **Search around** to follow a link (up to 4 steps), **Run** to see the count after each step and page through the last step's objects. **Save** (private or **Shared**), **Export CSV** / **Export Parquet** (background, with progress, downloadable for 24 hours), **Open in SQL Editor**. |
| **Studio** | `/studio` (InsightIQ, under Explore; the `apps` tab): pages built without code on the object model, like Palantir's Workshop. **New app** opens the editor: **Add** a **Table** (an object set's last step: start from a type, filters, **Search around**; columns, sort, rows per page), a **Filter** (a property of a type: tick one or more values in a list, none ticked meaning all, a text search, or a number range; it narrows the tables, numbers and charts it targets that have a step of its type) a **Number** (one of the type's metrics, or a count, or a property's sum, average, minimum or maximum, over an object set), a **Chart** (that value per group: a property of the objects or of the objects they were reached from, or a date per day, week, month, quarter or year; bar, horizontal bar, line, area, pie or donut, the top 5–50 groups) or a **Text**. Widgets sit on a 12-column grid: drag one by its handle, resize it from its corner, or move it one place up or down with its arrows (reading order: top to bottom, then left to right); click it to set it up in the panel on the right. A table's columns show in the order they are ticked, moved with their arrows; read functions on its type giving a number, text or yes/no can be ticked too (ƒ, computed for the page shown, or a scheduled function's stored values), and a table can sort by a scheduled one. **Buttons** ticks the actions and action functions a table offers (at most 8; on every row, one that creates an object above the table; each shows only to people who may run it), and **A click on a row opens its object beside the app** opens a panel with its properties, links, history and the same buttons. **Save** (private or **Shared**: everyone with the Studio tab). Opening an app shows it live: filters narrow the tables, column headers sort, Previous/Next page and **Rows per page** (for the viewer alone, not saved), titles link to object pages for users with the Objects tab; clicking a number, a bar or a row of a chart's table opens a side panel with the objects behind it (**Open as an object set**, Esc closes); on narrow screens the widgets stack. Everyone sees the data their own access allows. Only the owner or an admin sees **Edit** and **Delete app**. |
| **Audit log** | `/ontology/audit`, for admins (button on the Object Model page when the database is set): publishing, actions, sensitive reads and *view as user*, filtered by event, type and user. |

It's built with `base: "/insightiq/"` and the router's `/insightiq` basename (dev server: port 5175).
Layer colours are theme tokens of `@prooflix/ui` (`--layer-bronze`, `--layer-silver`, `--layer-gold`). Links to another product's page are full
page loads (`productHref`); the SQL Editor also accepts a query as `/ingestiq/sql?sql=…` for them.

## Sections, routes and screens

**Kafka connections.** Each Kafka connection has **Choose topics** (also its "connected · N topics" status), which opens a new Kafka job for it with the cluster's topics to tick; a connection whose jobs are running shows a spinner, "ingesting · <job>". A new connection's name and host have a suggestion Tab fills in ("kafka_local", "localhost"). Locally Kafka is the `prooflix-kafka` preview (localhost:9092); test messages come from the assets bundle's `kafka_test_producer` pipeline (started and stopped on its pipeline page).

**Runs as they happen.** A job's row (Ingestion) and its pipeline page show a spinner while a run is going ("processing · since … · N s", "Running now"). For a job that starts by itself (an enabled schedule or continuous) they check for runs every second, and a run shorter than that check still shows: for 1.5 s after it ends, the spinner says "just ran · 0.4 s" (`useJustRan` in `running-badge.tsx`).

**Back on every screen.** Every page of every product (IngestIQ, InsightIQ, Monitoring, Settings) starts with **← Back to …**, the screen it was opened from, named by that screen's title ("Back to Database CDC", "Back to Pipelines", "Back to run 1a2b…"). `PageHeader` shows it from the screen history `ScreenHistory` keeps for the browser tab (`@prooflix/ui/app/screen-history`): a screen is a path (IngestIQ also counts each ingestion method, `?method=`, through `ProductApp`'s `screenKey`); a change of any other query value stays on the same screen; visiting a screen already in the history cuts it back there, so Back never loops; a redirect replaces the screen it came from. A page can name itself (`screenName`, a run: "run <id>") and give a fallback for when it is opened directly (`back`: a run goes to its parent run or pipeline, an ingestion method to the menu); the first screen of a tab has no Back.

**AI Assist on every screen.** When AI Assist is set up (or for an admin, who can set it up), every screen has an **AI Assist** panel on the right. It starts hidden. The top bar has an **Ask AI Assist…** box (next to the search box): Enter opens the panel and asks right away, on the run page about that run, on every InsightIQ screen from your objects (it also explains the screen's error and answers how-to questions), elsewhere in the general chat, which sees no data (in the SQL Editor it appears under the SQL panel). The button beside the box shows and hides the panel, as does **›** in it, and the panel keeps its conversation while hidden; a red dot on the button means the screen shows an error. On small screens only the button shows. A divider on its left edge sets its width (drag, or focus it and use the arrow keys; double-click resets), remembered in the browser. The side menu's **AI Smart Search** link (in InsightIQ right under **Objects**, elsewhere above Dark mode) opens it straight in that full size and stays highlighted while it is open, like the page you are on. The expand button in its header makes it fill the screen under the top bar (the page is hidden but kept, the conversation in a centred column); the same button or **Esc** shrinks it back, and so does opening another page (an object link in an answer); a side menu item always leaves it and shows its page (hiding the panel), also the tab already open. The choice is remembered in the browser; small screens don't show the button, where the panel covers the screen anyway. It opens by itself when something fails: a failed run (run page), a failed query (SQL Editor), or any error message a screen shows (a save, import, test or delete that fails), once per error. On the run page and in the SQL Editor it holds their own AI Assist; on other screens it is a chat about Prooflix and the current screen, which offers to explain the error the screen shows. It goes step by step: first the offer to explain the screen's error, then the explanation, and only after an answer that says a setting change might fix the problem do users with the System tab get **Do you want AI Assist to fix it?** (not after plain questions or explanations). When an answer points to a screen ("take me to Alerts"), it has an **Open …** button for it (only screens the user has): it proposes System tab settings to change (shown as current → new, never secrets) and steps to do yourself; **Apply changes** saves the settings and **Restart server** applies them. Each question sends the question, the screen's name and that error (values that look like secrets masked) to Claude, never data. On wide screens (1280 px and up) it is a column beside the page; on narrower ones it slides over the page from the right.

Each product's sidebar is its one menu: IngestIQ's is grouped into **Build** (Pipelines, Ingestion, Workspace), **Data** (SQL Editor, Catalog, Exports) and **Monitor** (Alerts), Settings & Management's into **Platform** (System, Notifications, AI Assist) and **Access** (Users), Monitoring's into **Cluster** (Kubernetes); a user sees the tabs an admin gave them, and the product switcher in the top bar moves between products. **Collapse** shrinks it to an icon rail (remembered in the browser). The top bar has the search box: **Ctrl+K / ⌘K** opens the command palette, which jumps to any page of the product and runs actions (dark mode, sign out), plus the product's own: in IngestIQ pipelines, ingestion jobs, tables (open in the Catalog or query in the SQL Editor) and recent runs (run a pipeline or a job, new pipeline, new query), in Settings add user, offering only what the user's tabs allow. On small screens the menu is a row of icons in the top bar. Each section remembers the last page you
opened in it, except Pipelines, Ingestion, Objects, Smart Fields & Actions and Entity Guard, which always open their start screen.

```mermaid
flowchart LR
    root["/"] -->|redirect| PL

    subgraph Pipelines["Pipelines section"]
        PL["/pipelines<br/>pipelines + all runs"] --> NEW["/pipelines/new"]
        PL --> PD["/pipelines/:id<br/>trigger · Graph · YAML · Runs"]
        PD -->|"pipeline task"| PD
        PD -->|Run| RD["/runs/:id<br/>live graph, Output,<br/>run hierarchy"]
        PL -->|"run / running badge"| RD
        RS["/runs"] --> RD
        RD -->|"sub-run / parent"| RD
        NEW -->|Save| PD
    end

    ING["/ingestion<br/>connections, jobs"] -->|"job / last run"| PD
    SQL["/sql<br/>SQL Editor"]
    CAT["/catalog<br/>schemas and tables"] -->|"Query in SQL Editor"| SQL
    WSP["/workspace<br/>files, import,<br/>new / switch workspace"]
    WSP -->|"Open in Pipelines"| PD
    PD -->|"Open in Workspace"| WSP
    SYS["/system<br/>system parameters"]
```

| Screen | What it shows |
|---|---|
| **Pipelines** | Every pipeline of the active workspace: project, task count, sub-pipelines (links), trigger with next run, a valid / N errors badge, a **running** badge while a run is going, and Run (plus **Stop** while it is running). **Run** starts a run with the default parameters; the arrow on the right of Run opens a menu with **Run with parameters…**, a small panel with each parameter the pipeline declares in its YAML (in the workspace bundle; defaults filled in, editable) and its own **Run**. A pipeline with a required parameter that has no default opens that panel on Run. Below, all runs with search, split by a draggable divider; a failed run has a **Show error** link (its error on hover) that opens the run with the failed task's error and printout shown (`/runs/<id>?task=<key>`). |
| **Pipeline detail** | Header (the pencil by the name edits the name and description, `pipeline-details-form.tsx`) with a running badge and, while it runs, **Stop**; while a run of the pipeline is going, its **Output** panel (every task's printout, live) shows under the graph, and stays for the visit once the run ends; the **Trigger** card (schedule, next run, pause/resume, editor with presets or a cron of 5 or 6 fields and a preview of the next runs); a **Latest run** card that becomes **Running now** while a run is going; the same split **Run** button (the panel has one field per declared parameter: a text, number or date field, a checkbox or a list of choices by type, with the default, the description, a required mark and a preview check; the server checks every value again; `?run=1` opens it). Tabs: **Graph** (clicking a task shows the code it runs and its definition; **Add pipeline step**, and **Edit step** in its ⋯ menu, open `pipeline-step-panel.tsx`: the pipeline to run, its parameters and its place; **Add ingestion step**, and **Edit ingestion** in an ingestion step's ⋯ menu, open `ingest-step-panel.tsx`: the method, what it reads, the steps it runs after and those that wait for it; **Delete step** in any step's ⋯ menu, for admins, removes it), **YAML** (Validate / Save, Cmd/Ctrl+S), **Runs** (also runs started as a sub-pipeline), **API** (how another system starts the pipeline: a curl call with the declared parameters and one for the run's status; create a pipelines token, limited to this pipeline unless unticked and shown once; list and revoke the tokens that can start it, everyone's for an admin). |
| **Run detail** | The DAG colored by live task status, the run hierarchy, parameters and outputs (a divider between the two columns sets the side column's width, remembered in the browser). Below the graph, the **Output** panel: every task's printout in the order they ran (sub-pipeline tasks nested), updating live and following the newest line. Clicking a task shows only its printout. **Stop** while active, Run again when finished. When the run failed, the **AI Assist** panel on the right opens by itself: it offers to find out why the run failed and, once the user agrees, shows what went wrong, the task where it started and numbered steps to fix it (**›** or **Not now** hides it). Under the explanation, users with the Workspace tab get **Do you want AI Assist to fix it?**: **Fix it** shows the changes it proposes to the run's pipeline YAML and task code as diffs (with the pipeline checks' problems, if any), and **Apply changes** saves them (refused if a file changed meanwhile); **Discard** drops them. Nothing is saved or run before that; Run again checks the fix. A question box is always at the bottom of the card, before and after the explanation (**Enter** sends, **Shift+Enter** adds a line); the questions and answers stay until the page is left. Distributed runs have a **Compute** card: the profile, what the worker is doing or waiting for, the executors in use, and how far the Spark stages running now are. The runs list says **Waiting for compute** beside a run that waits. |
| **Ingestion** | Two tabs: **Sources** and **Flows** (`?view=flows`). Sources: first the **method**, six cards: **Direct from a database**, **Shared folder**, **Cloud storage**, **Database CDC**, **Kafka stream** or **File upload** as cards on the Ingestion menu (three per row on wide screens, stretched to fill the screen's height); choosing one opens its own screen (in the address as `?method=`) with **Back to ingestion**, its state badge and Start / Stop above its steps. Each card has its own colour and a state badge (*Live*/*Running*, *Failed*, *Paused*, *OK*, *Ready* or *Not set up*); one in use shows its jobs, rows written, last run and next scheduled run (each to the second, with how long ago or until; `GET /api/ingestion/methods`), the last 24 hours as a line (rows per hour, failures in red), its schedules and Start / Stop; one not set up (dashed) shows what it reads, when to choose it and **Connect** (or **New job** when a connection exists). Each method's screen has numbered steps with a tick once done. **Shared folder** (`folder-ingestion.tsx`): 1. choose the source data folder (`source/` links to it; **Reset** clears the choice, back to the workspace's own empty folder even over the server default, and **Use default** brings the server default back; no files are touched), 2. choose the tables to ingest (each sub-folder with files: file count, size, format, and a checkbox; the checkbox on top ticks **All**, which also takes sub-folders added later; the choice is remembered in the browser), 3. the system start date a table's first run reads files from (a link to Settings → System), and the pipelines that read the folder (those with a `source_dir` parameter, like Bronze) with their schedule (an on/off switch: off pauses it, shown as *Schedule paused*, while **Run** still works), **Schedule…** and **Run**; a pipeline that also declares a `tables` list parameter (Bronze does) runs with the chosen tables (`tables: [...]`, empty = all), while a schedule reads them all; one that declares `from_date` and `to_date` (Bronze does) also has **Dates…**, a panel to ingest the files changed between two days (both included, either side open), read before or not, whose rows replace those from the same files. **Direct from a database**: 1. connect, 2. choose the tables (New ingestion job), 3. run or schedule the jobs. **Database CDC** (MySQL, PostgreSQL, SQL Server): 1. connect, 2. **prepare the database** (each connection's checks, with the statement that fixes a missing one, and **Check** again), 3. choose the tables (no watermark or start date; key columns are required, by default the primary key), 4. run or schedule; **Reset** takes new snapshots. **Cloud storage**: 1. connect to a bucket or container (Amazon S3 or S3-compatible, Azure Blob / ADLS, Google Cloud Storage; endpoint, TLS, bucket, key), 2. choose the folders (each folder with files: count, size, format, newest file; a filter; each folder's bronze table and file format: CSV, JSON, Parquet or Avro; a start date), 3. run, schedule or run continuously; **Reset** reads every file again. **File upload** (`file-upload.tsx`, no connection): 1. choose files (drop them or click; CSV, TSV, JSON lines, Parquet, Avro; up to 1 GB each, one format per table; problems shown before uploading), 2. name the bronze table (filled in from the first file's name; existing upload tables offered) and **Add the new files** or **Replace the table**, then **Upload and load** (a file uploaded again under its name makes it a Replace), with progress and the run's status; 3. the uploaded tables (files, size, last upload, last load's status linking to the run) with **Load**, **Replace** and delete (files and job; the bronze table stays). A source card notes "used by N flows" when a flow ingests with it. **Flows** tab (`flow-ingestion.tsx`, see [ingestion-flows-design.md](ingestion-flows-design.md)): 1. **New flow**, 2. the flows (steps as icons, trigger and next run, last run linking to it, **Run now** (a flow with parameters opens the run form first) / **Stop**, edit, delete). The editor (`?method=flow&flow=<id>` or `new`) has the flow's id, name, description, its **parameters** (name, type, required, default, description) and schedule, then its steps as numbered cards (each kind's colour: **Ingest tables**, **Run workspace code**, **Run pipeline**, **Rebuild fast search**; their values, references as chips; ↑ ↓ to reorder, delete warns when a later step uses its output) and **Add step**. Clicking a card opens its panel: ingest: method, a connection of that type, start date and the tables, topics or folders (suggested from the source) with bronze table, watermark, keys or format; code: a function of the project's `src/` grouped by module, with a filter, its docstring and file, and a typed field per argument (its default as a hint, a JSON hint for lists and objects) and its known output keys; pipeline: the pipeline and a field per declared parameter; rebuild fast search: the object types with Fast search on (or every one, including types added later) and **New changes only** (the table's new Delta versions) or **From scratch**. Every value field has **{x}**: insert a flow parameter, an output of a step it runs after (known keys, or type one), `run.id` or `system.start_date`. Each step also has its name (renaming it updates the references to it), **Runs after** (the step before, or chosen earlier steps: side by side), retries and a timeout. The graph beside it updates as you edit; problems found before sending are listed (Save stays off), **Validate** asks the server (`POST /preview`) and **View YAML** shows the file it would write; **Save** / **Create flow**, **Run** (saved flows). Rebuild fast search steps need the Object Model tab. Run workspace code and Run pipeline steps need the Pipelines tab too: without it they are greyed out in **Add step**, and a flow that has them is listed but can't be run, changed or deleted. **Kafka stream**: 1. connect to Kafka (bootstrap server, security), 2. choose the topics (partitions and messages shown; each topic's bronze table and JSON or text values; a start date), 3. run or schedule; **Reset** reads the topics again from the start. CDC, Kafka and Cloud storage jobs are **Scheduled** or **Continuous** (always running, changes in bronze within seconds; the job's row shows a live dot, **Start** instead of Run now, and **Stop** pauses it; it starts again by itself after a failure or a server restart). Each method lists only its own connection types and jobs; a job's **Name** box fills in its id on Tab. **Database connections**: name, type (with its icon), JDBC URL, user and a **Test** result; the form asks for the fields of the chosen type (Oracle: service name or SID; SQL Server: encryption options). **Ingestion jobs**: connection, tables, start date, trigger (a scheduled job has an on/off switch: off pauses its schedule, shown as *disabled*, while **Run now** still works; on resumes it), last run, and **Run now** (**Stop** while running), edit, delete. The job editor lists the database's tables (with a filter, and a checkbox on top that ticks all the tables shown); each ticked table opens to choose its columns, bronze table name (by default the same as in the database, with **Same as database** to go back to it, and a warning when another job writes that table, or when the bronze table exists already and no ingestion job writes it (no `_source_table` column, e.g. Bronze from the shared folder): the editor then offers **Rename to <connection>_…**, since mixing two sources fails when a column's type differs) and watermark column (or a full copy), the **key columns** (default: the primary key; rows already in bronze are overwritten by key, none: appended), and the trigger is the same editor as a pipeline's. A new job whose id an existing job already has says so and offers **Update existing job** (its tables, start date and trigger are replaced) instead of Create job; an id taken by another pipeline asks for another id. Checkboxes select jobs for **Run selected**; **Run all** starts every job; **Reset** (the ↺ button of a job) forgets its progress and runs it now from its start date (else the system start date, else the beginning), replacing those rows in bronze rather than duplicating them (tables with a numeric watermark are skipped); **Ingest dates** (per job, or for the selected / all jobs) opens a panel to ingest the rows between two dates. Database CDC jobs have it too: it replays the change log between the two dates (MySQL's binary logs, SQL Server's change tables; not PostgreSQL, whose slot keeps only unread changes), filling in changes bronze is missing without overwriting newer rows. A continuous job's trigger has an on/off switch: off stops it (it stays stopped), on starts it. The job editor says above **Create job** when a chosen bronze table is already written by another job (the reason it can't be saved), with **Rename to …**. The list is paged. |
| **SQL Editor** | **Run** (⌘/Ctrl + Enter) runs the query at the cursor (right after its `;` still counts), or the selected text; **Run all** (⌘/Ctrl + Shift + Enter) runs every query in the editor one after the other. Queries are split by the server (`/api/sql/statements`); with more than one, each result gets its own tab (**Result 1**, **Result 2**…, with a spinner while it runs, a tick and its row count, or a red mark and its error; the shown statement's SQL under the tabs), and a failure doesn't stop the next ones. **Describe what to find** above the query tabs (**⌘I / Ctrl+I** from anywhere on the page, AI Assist on): a request in words, or how to change the query in the editor, becomes a proposed SELECT shown for review with its explanation; **Accept** puts it in the editor, **Accept and run**, **In a new tab**, **Regenerate**, **Reject** (Esc). Nothing changes or runs before that, and only table and column names are sent. Query tabs saved in the browser, completion of table and column names, results grid, Save SQL / Load SQL (`.sql` files), the **Schemas** list beside the editor (the same tree as the Catalog: catalog › schema › table › columns, then **Files and datasets**). In the **AI Assist** panel on the right (see AI Assist on every screen), a failed query opens it by itself and offers to explain the error and suggest a fix, which can be run or put in the editor. |
| **Catalog** | Catalogs, schemas and their tables with columns and row counts. The tree starts from the real catalogs: each one (such as `tenant1`) with its schemas (`bronze`, `silver`, `gold`) and their Delta tables (at their current version), so the path in the tree is the name SQL accepts (`tenant1.bronze.accounts`); a Delta table's data files are never listed as tables. Schemas outside a catalog (Parquet files in `data/` as `main`, projects' data, datasets in `catalog/`) come last, in a **Files and datasets** group. Import CSV/JSON as tables; Export as CSV or Parquet ZIP, or **To a database…**, which opens **Exports** for what is selected. **Drop schema** (on a schema's panel) asks whether to **hide it from the GUI** (its data stays in the data lake; **Hidden schemas** under the tree restores it) or **delete it permanently from the data lake** (admins only when users are on; type the schema name to confirm). The delete dialog warns that pipelines streaming from those tables fail until their streaming checkpoints are deleted too, since Prooflix doesn't delete checkpoints. Clicking a catalog (a tenant such as `tenant1`) opens its panel with its schemas and **Drop catalog**, which does the same for all of them at once. A draggable divider sets the tree's width (double-click resets it). |
| **Exports** | `/exports` (`exports-page.tsx`), for users with both the Catalog and the Ingestion tab: the exports of gold tables to PostgreSQL, MySQL, SQL Server, Oracle or ClickHouse, with their schedules, last runs and next run (counting down) (Run, Stop, edit, delete), and the form that adds one: the connection (add, test, edit or delete it there; the form is Ingestion's, `connection-form.tsx`), the tables, their names in the database and what a run does with each (full refresh, or merge by the key columns ticked), the trigger. It asks before replacing a table that is already there. `?table=` or `?schema=` starts a new export with those tables ticked |
| **Workspace** **Edit** opens a text file in an editor (Tab indents, Ctrl/Cmd+S saves); saving is refused if the file changed since you opened it, with **Reload the file** to start again. | The list of workspaces (the active one in bold, with each one's git branch and a mark on copies) above the active workspace's file tree; a file or folder viewer (the top folder has **Remove workspace**); **Import Workspace** (choose or drop a folder, then choose how to import it: **work on it in place**, where it is on the server, on the git branch checked out there (Prooflix finds the folder and fills in its path), or **copy it into `PROOFLIX_HOME/workspaces`** (the default); a link gives a server path instead, for a folder on another computer), **New workspace** (folder picker on the server, creates `pipelines/` and `src/`), **Switch workspace** (make another active, open another folder, remove from list). Removing a workspace only takes it off the list. |
| **System** | Every system parameter (`PROOFLIX_*`, see [server.md](server.md#configuration)): its value in use, default and source (edited here, environment or default). The pencil edits a value in place (a folder browser for folders, a date picker for the start date, a text box otherwise); the arrow removes the edited value. Edited values show **Restart to apply** until **Restart server** (in the header and in the banner) applies them. |
| **Alerts** | Two tabs. **Alerts** (the default) lists the alerts raised; **Definitions** (`?tab=definitions`) holds the **alert rules** (message format with ready-made presets or a regular expression, a live "Try a log line" check showing the fields, severity, cooldown, all or chosen pipelines, all or chosen channels; pause, edit, delete), **Channels** (the channels alerts can go to, read-only, with **Manage in Settings**: they are added and changed in Settings & Management → Notifications); the Alerts tab is **Recent alerts** (paged, with each channel's delivery; delete one, the selected ones, or all). Admins, and users given the Alerts permission. |
| **Notifications** | Where alerts go, for IngestIQ's alert rules and Monitoring's limits alike. **Channels**, each with a name to choose it by: Email (the outgoing mail server, account and the addresses or mailing lists it sends to, each field with a plain hint), Slack, Microsoft Teams or webhook, as many of a kind as needed (one per Slack group or mailing list). Each shows where it sends, what uses it (rules, limits) and **Test**; **Add channel**, **Duplicate** (a copy to change only what differs; secrets left as `********` keep the copied value), **Edit** and **Delete** (not while a rule or limit sends to it). Saving sends a test alert. |
| **AI Assist** (admins) | The Claude account AI Assist uses: on or off, the saved key as a masked row (`sk-ant-api03-••••••••abcd`, when it was saved, **Replace** and **Remove**), the model (each with its price per million input and output tokens, and a rough cost per answer) and the effort; **Test connection** checks the key without using tokens. |
| **Users** (admins) | Every user with their role, tabs and last sign-in; **Add user** and edit (role, the tabs they see as checkboxes, set a new password with a live check of the rules), disable / enable, delete. |
| **Login** | On the portal (`/`), the only sign-in page: user name and password, or, with no users yet, creating the first admin. After signing in, the portal's Home. The signed-in user is in every product's top bar, with **Change password** and **Sign out**; the menu shows only that user's tabs. |

## Component tree

```mermaid
flowchart TB
    App["main.tsx<br/>installDomGuard · QueryClientProvider"] --> R["RouterProvider"]
    R --> Shell["AppShell<br/>(sidebar, tabs, Outlet)"]
    Shell --> PLP["PipelinesPage"]
    Shell --> PDP["PipelineDetailPage"]
    Shell --> NPP["NewPipelinePage"]
    Shell --> RLP["RunsPage"]
    Shell --> RDP["RunDetailPage"]
    Shell --> SQP["SqlEditorPage"]
    Shell --> CTP["CatalogPage"]
    Shell --> WKP["WorkspacePage"]

    PLP --> RB1["RunButton · RunningBadge"]
    PLP --> RT1["RunsTable"]
    PDP --> TC["TriggerCard"]
    PDP --> PG1["PipelineGraph"]
    PDP --> TCV["TaskCodeView"]
    PDP --> YE1["YamlEditor"]
    PDP --> RPF["RunPipelineForm"]
    PDP --> RB2["RunningBadge"]
    NPP --> YE2["YamlEditor"]
    RLP --> RT2["RunsTable"]
    RDP --> PG2["PipelineGraph<br/>(with statuses)"]
    RDP --> RO["RunOutput"]
    RDP --> TRP["TaskRunPanel"]
    RDP --> RTV["RunTreeView"]
    SQP --> DG1["DataGrid"]
    CTP --> CIP["CatalogImportPanel"]
    CTP --> DSP["DropSchemaPanel"]
    WKP --> ICP["ImportCodePanel"]
    WKP --> NWP["NewWorkspacePanel"]
    WKP --> SWP["SwitchWorkspacePanel"]
    NWP --> FP["FolderPicker"]
    SWP --> FP
```

## Data flow

All server access goes through `src/lib/api.ts`.

* `request()` wraps `fetch`, parses JSON and turns error responses into an
  `ApiError` with the server's `errors` list, which `ErrorAlert` displays.
* Query hooks: `usePipelines`, `usePipeline(id)`, `useTaskCode(id, task)`,
  `useRuns({pipeline, rootOnly})`, `useRunTree(id)`, `useWorkspaceTree`,
  `useWorkspaceFile(path)`, `useWorkspaces`, `useDirs(path)`, `useCatalog`,
  `useSqlTables`, `useHiddenSchemas`.
* Mutation hooks: `useStartRun`, `useCancelRun`, `useSavePipeline`,
  `useSetSchedule`, `useDeletePipeline`, `useImportWorkspace`,
  `useRemoveWorkspaceItem`, `useCreateWorkspace`, `useActivateWorkspace`,
  `useForgetWorkspace`, `useSqlQuery`, `useCatalogImport`, `useDropSchema`, `useDropCatalog`,
  `useRestoreSchema`. They invalidate the
  affected queries on success; switching the workspace drops every cached
  query, since all pages' data changes with it.

### Live updates by polling

```mermaid
sequenceDiagram
    participant Page as RunDetailPage
    participant Q as TanStack Query
    participant API as /api/runs/{id}/tree

    Page->>Q: useRunTree(id)
    loop refetchInterval
        Q->>API: GET
        API-->>Q: RunTree (statuses, task logs)
        Q-->>Page: re-render graph, Output panel, tree
        alt the run or any child run is still active
            Q->>Q: poll again in 1 s
        else everything finished
            Q->>Q: stop polling
        end
    end
```

`useRuns` polls every second while any listed run is active, otherwise every
5 seconds. The Pipelines list derives its **running** badges from it, so a
scheduled run shows up within a few seconds. The list itself is read again every
10 seconds, and so is an open pipeline that has an active schedule, so their
**next** run times move on.

## The DAG view

`PipelineGraph` has no graph-library dependency:

1. Each task's **column** is the length of its longest dependency chain from a
   root task, so every edge points to the right.
2. Tasks within a column keep their YAML order.
3. Edges are SVG cubic Béziers from the right side of the source node to the
   left side of the target node.
4. Nodes are absolutely positioned HTML elements, so they can use the regular
   shadcn/Tailwind styles, icons and status colors.

The same component serves the definition view (no statuses) and the run view
(statuses from `TaskRun`), so the two screens always look alike.

## Page translation and extensions

Browser page translation and some extensions replace text nodes with their own
elements. React still holds the original nodes, so the next update that adds a
spinner next to such a text used to crash the page ("Failed to execute
'insertBefore' on 'Node'"). Two measures prevent this:

* `index.html` sets `translate="no"` and Google's `notranslate`, so Chrome does
  not offer to translate the app.
* `lib/dom-guard.ts`, installed before React renders, makes `insertBefore` and
  `removeChild` tolerate nodes that something else has moved. Icons that swap
  inside buttons also sit in a wrapper that never changes.

## shadcn/ui usage

* `components.json` holds the standard shadcn configuration, so more components
  can be added with `npx shadcn@latest add <component>` (for example `dialog`,
  `dropdown-menu`, `sonner`).
* Primitives in `components/ui/` are owned source code, not a package, and can
  be edited freely.
* Theme tokens (`--background`, `--primary`, ...) are CSS variables in
  `index.css`, with a `.dark` override. Status colors (`--status-running`,
  `--status-failed`, ...) are added as extra tokens and used as Tailwind
  classes such as `text-status-failed`.
* The theme follows the system setting until the user picks one with the
  sidebar toggle. The choice is saved in `localStorage`, as are per-viewer
  layout choices (panel sizes, SQL query tabs).

## Development

```bash
npm install        # once, at the repository root (npm workspaces)
cd products/ingestiq/client
npm run dev        # http://localhost:5173, proxies /api to the Python server
npm run build      # type-check and build to client/dist
```

IngestIQ is built with `base: "/ingestiq/"` and its router uses the `/ingestiq` basename.
When `client/dist` exists, the Python server serves it at
`http://127.0.0.1:8000/ingestiq/`, and the portal's build at `/`, so production needs only
one process. Old links at the root (`/pipelines/...`) are redirected to `/ingestiq/...`. The page is
served with `no-cache` and the hashed assets as immutable, so a reload always
picks up a new build.

## Monitoring (`products/monitoring/client`)

Monitoring, served at `/monitoring/`, has one tab, **Kubernetes** (`monitoring`), with five views under
`/kubernetes/<view>`:

- **Overview**: the cluster's CPU and memory (percent of allocatable, an area chart of the history the server
  keeps), the nodes with usage bars (amber from 75%, red from 90%) and the namespaces using the most memory.
- **Nodes**: a card per node with CPU and memory, bars and charts.
- **Pods**: every pod, filtered by namespace (`?namespace=`, with that namespace's charts) and name, sorted by
  memory or CPU, as a percentage of its limits when it has them; a row opens the pod's charts.
- **Limits**: the limits (CPU or memory; nodes, namespaces or pods by name or `*` pattern; a percentage or an
  absolute value in millicores, cores, MiB or GiB; severity, minutes above it, cooldown, channels of IngestIQ's
  Alerts tab), with the targets above each now. **Add limit** (also a search command) opens the editor;
  `?new=1` opens it directly. The tab shows a red count of firing alerts.
- **Alerts**: the alerts limits raised, with each channel's delivery. **Dismiss** (or **Dismiss all**) marks them seen: they move under **Show dismissed**, with who dismissed them and when, and the tab's badge counts the rest.

A range picker in the header (**Last hour**, 6 hours, 24 hours, 7 days; `?range=`, kept across views) sets every
chart; ranges there is no history for are disabled (in memory only the last hour: the status line says to set
`PROOFLIX_DATABASE_URL`). The status line names the source (Prometheus or metrics-server and its context), when it
last sampled and where history is kept, with a warning when samples can't be stored in the database. Limits are
set in minutes above the limit (**For (minutes)**). Usage refreshes every 15 s; **Refresh now** samples the
cluster at once. Without credentials the views show a
**Kubernetes isn't configured** card that says how to set it up (in-cluster, a kubeconfig, or Prometheus) and **Check again**; after a failed poll an error
with the time of the last good data. IngestIQ's Alerts tab shows these alerts too, linked to the Limits view.

```bash
cd products/monitoring/client
npm run dev        # http://localhost:5177, proxies /api to the Python server
npm run build      # type-check and build to client/dist (served at /monitoring/ by the server)
```

## Portal (`products/portal/client`)

The enterprise portal, served at `/`. It's the only sign-in page: other products send a
signed-out user to `/` (`goToSignIn`). After signing in, the portal always shows **Home**: a
greeting that follows the time of day with a one-line status ("Everything's running." or how many things need a look) and red and amber chips linking to them (failed runs in the last 24 h, Kubernetes alerts to look at), **Jump to a screen** (type part of a screen's name, ↑ ↓ and Enter; "/" or ⌘K focuses it) over the screens the user can open, and a tile per product from `PRODUCTS` with its colour bar and live figures from `/api/home` (IngestIQ: runs in 24 h, failed, last run or running now; InsightIQ: object types and objects in fast search; Monitoring: cluster CPU and memory), refreshed every minute, and below them, under **Administration**, a
**Settings & Management** link for users who can open it (admins, and users with the System tab). A product the user can open is a link. A product the server
doesn't serve yet shows **Coming soon**, and one the user has no tab of shows
**No access**. A user can open a product when they have one of its tabs (`visible_products`
from `/api/auth/status`). The portal has no side menu: it uses `ProductShell` with no items.

```bash
cd products/portal/client
npm run dev        # http://localhost:5174, proxies /api to the Python server
npm run build      # type-check and build to client/dist (served at / by the server)
```
