import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  BellRing,
  Boxes,
  Database,
  FolderTree,
  LayoutDashboard,
  Library,
  Network,
  Send,
  ShieldCheck,
  Sigma,
  Waypoints,
  SlidersHorizontal,
  UsersRound,
  Workflow,
} from "lucide-react"

import { AiAssistIcon } from "../ai-assist/icon"
import type { Product } from "../lib/products"
import type { Section } from "./sections"

/** A tab of one of the products. The server gives access per tab (TAB_PATHS, PRODUCT_TABS in auth.py). */
export interface Screen extends Section {
  product: Product["id"]
}

/** Each product's menu groups, in order. */
export const GROUPS: Record<"ingestiq" | "insightiq" | "monitoring" | "settings", { id: string; label: string }[]> = {
  ingestiq: [
    { id: "build", label: "Build" },
    { id: "data", label: "Data" },
    { id: "monitor", label: "Monitor" },
  ],
  insightiq: [
    { id: "model", label: "Model" },
    { id: "explore", label: "Explore" },
    { id: "act", label: "Act" },
  ],
  monitoring: [{ id: "cluster", label: "Cluster" }],
  settings: [
    { id: "platform", label: "Platform" },
    { id: "access", label: "Access" },
  ],
}

/**
 * Every tab of every product, in menu order: one list, so each product's menu, the Users tab's tab
 * picker and links between products (AI Assist's "Open …" button) agree.
 */
export const SCREENS: Screen[] = [
  {
    id: "pipelines",
    product: "ingestiq",
    group: "build",
    label: "Pipelines",
    icon: Workflow,
    color: "#378ADD",
    home: "/pipelines",
    prefixes: ["/pipelines", "/runs"],
    suggestions: [
      "How do I create a pipeline?",
      "How do I schedule a pipeline to run every night?",
      "Why would a run fail, and where do I see its logs?",
    ],
  },
  {
    id: "ingestion",
    product: "ingestiq",
    group: "build",
    label: "Ingestion",
    icon: ArrowDownToLine,
    color: "#1D9E75",
    home: "/ingestion",
    prefixes: ["/ingestion"],
    suggestions: [
      "How do I ingest a table from a database?",
      "How do I ingest files from a shared folder?",
      "How do I schedule an ingestion job?",
    ],
  },
  {
    id: "workspace",
    product: "ingestiq",
    group: "build",
    label: "Workspace",
    icon: FolderTree,
    color: "#BA7517",
    home: "/workspace",
    prefixes: ["/workspace"],
    suggestions: [
      "What's in the workspace folder?",
      "How do I add Python code a task can call?",
      "How do I link a data lake folder?",
    ],
  },
  {
    id: "sql",
    product: "ingestiq",
    group: "data",
    label: "SQL Editor",
    icon: Database,
    color: "#7F77DD",
    home: "/sql",
    prefixes: ["/sql"],
    suggestions: [
      "How do I query a table in the lakehouse?",
      "Which SQL functions can I use here?",
      "How do I export query results?",
    ],
  },
  {
    id: "catalog",
    product: "ingestiq",
    group: "data",
    label: "Catalog",
    icon: Library,
    color: "#D85A30",
    home: "/catalog",
    prefixes: ["/catalog"],
    suggestions: [
      "How do I find a table and its columns?",
      "What do bronze, silver and gold mean?",
      "How do I see a table's history?",
    ],
  },
  {
    id: "exports",
    product: "ingestiq",
    group: "data",
    tab: ["catalog", "ingestion"], // the Catalog's tables, through Ingestion's connections: needs both
    label: "Exports",
    icon: ArrowUpFromLine,
    color: "#0F8AA6",
    home: "/exports",
    prefixes: ["/exports"],
    suggestions: [
      "How do I copy a gold table to a database?",
      "How do I export to ClickHouse every night?",
      "What happens to a table that is already in the database?",
    ],
  },
  {
    id: "alerts",
    product: "ingestiq",
    group: "monitor",
    label: "Alerts",
    icon: BellRing,
    color: "#E24B4A",
    home: "/alerts",
    prefixes: ["/alerts"],
    suggestions: [
      "How do I add a Slack or webhook channel?",
      "How do I alert on a pipeline's log line?",
      "Where do I see alerts that were sent?",
    ],
  },
  {
    id: "ontology",
    product: "insightiq",
    group: "model",
    label: "Object Model",
    icon: Network,
    color: "#8B5CF6",
    home: "/ontology",
    prefixes: ["/ontology"],
    suggestions: [
      "How do I create a new object type?",
      "How do I link two object types?",
      "How do I add a function on objects?",
    ],
  },
  {
    id: "lineage",
    product: "insightiq",
    group: "model",
    tab: "ontology", // the Object Model's access
    label: "Lineage",
    icon: Waypoints,
    color: "#4F46E5",
    home: "/lineage",
    prefixes: ["/lineage"],
    suggestions: [
      "How do I see where an object's data comes from?",
      "How do I find what breaks if I change a table?",
      "Why is an arrow of the lineage dashed?",
    ],
  },
  {
    id: "objects",
    product: "insightiq",
    group: "explore",
    label: "Objects",
    icon: Boxes,
    color: "#DB2777",
    home: "/objects",
    prefixes: ["/objects"],
    suggestions: [
      "How do I search for an object?",
      "How do I run an action on an object?",
      "What does fast search do?",
    ],
  },
  {
    id: "apps",
    product: "insightiq",
    group: "explore",
    label: "Studio",
    icon: LayoutDashboard,
    color: "#0891B2",
    home: "/studio",
    prefixes: ["/studio", "/apps"], // /apps: its old name, redirected to /studio by InsightIQ's router
    suggestions: [
      "How do I build an app in Studio?",
      "How do I add a filter that narrows a table?",
      "How do I share an app with my team?",
    ],
  },
  {
    id: "functions",
    product: "insightiq",
    group: "act",
    tab: "ontology", // the Object Model's access
    label: "Smart Fields & Actions",
    icon: Sigma,
    color: "#D97706",
    home: "/functions",
    prefixes: ["/functions"],
    suggestions: [
      "How do I add a smart field to objects?",
      "How do I show a smart field as a column?",
      "How do I compute a smart field on a schedule?",
    ],
  },
  {
    id: "entity-guard",
    product: "insightiq",
    group: "act",
    tab: "ontology", // the Object Model's access
    label: "Entity Guard",
    icon: ShieldCheck,
    color: "#059669",
    home: "/entity-guard",
    prefixes: ["/entity-guard"],
    suggestions: [
      "How do I get notified when objects enter a set?",
      "How do I run an action on new objects automatically?",
      "Why didn't my guard fire?",
      "Where do I see the objects my guards acted on?",
    ],
  },
  {
    id: "monitoring",
    product: "monitoring",
    group: "cluster",
    label: "Kubernetes",
    icon: Activity,
    color: "#0891B2",
    home: "/kubernetes",
    prefixes: ["/kubernetes"],
    suggestions: [
      "How do I set a CPU or memory limit?",
      "Why didn't my limit raise an alert?",
      "How long is the usage history kept?",
    ],
  },
  {
    id: "system",
    product: "settings",
    group: "platform",
    label: "System",
    icon: SlidersHorizontal,
    color: "#888780",
    home: "/system",
    prefixes: ["/system"],
    suggestions: [
      "Which settings need a server restart?",
      "How do I connect the object model's database?",
      "How do I turn on the MCP server?",
    ],
  },
  {
    id: "notifications",
    product: "settings",
    group: "platform",
    label: "Notifications",
    icon: Send,
    color: "#D85A30",
    home: "/notifications",
    prefixes: ["/notifications"],
    suggestions: [
      "How do I send alerts to a Slack channel?",
      "How do I send alerts to two different mailing lists?",
      "How do I set up the mail server for email alerts?",
    ],
  },
  {
    id: "users",
    product: "settings",
    group: "access",
    label: "Users",
    icon: UsersRound,
    color: "#639922",
    home: "/users",
    prefixes: ["/users"],
    suggestions: ["How do I add a user?", "How do I give a user access to a tab?", "How do I reset a user's password?"],
  },
  {
    id: "ai-assist",
    product: "settings",
    group: "platform",
    label: "AI Assist",
    icon: AiAssistIcon,
    home: "/ai-assist",
    prefixes: ["/ai-assist"],
    suggestions: [
      "How do I add a Claude account?",
      "Which model does AI Assist use?",
      "What data does AI Assist send to Claude?",
    ],
  },
]

export const productScreens = (id: Product["id"]) => SCREENS.filter((s) => s.product === id)
