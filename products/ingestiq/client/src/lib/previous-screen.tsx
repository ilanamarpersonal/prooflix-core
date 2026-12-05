import { useEffect } from "react"
import { useLocation } from "react-router"

import { METHOD_TITLE } from "@/components/ingestion-activity"
import type { IngestionMethod } from "@/components/ingestion-steps"

/** The screen before this one (a path with its query), kept for the tab's life so a reload keeps it too. */
const KEY = "ingestiq-screens"

type Screens = { previous: string | null; current: string | null }

function load(): Screens {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? "") as Screens
  } catch {
    return { previous: null, current: null }
  }
}

const pathOf = (href: string) => href.split("?")[0]

/** Remembers the screen before the current one. A change of query only (a tab, a selected task) is the same screen. */
export function ScreenTracker() {
  const { pathname, search } = useLocation()
  useEffect(() => {
    const href = pathname + search
    const screens = load()
    if (screens.current === href) return
    const next =
      screens.current && pathOf(screens.current) !== pathname
        ? { previous: screens.current, current: href }
        : { ...screens, current: href }
    sessionStorage.setItem(KEY, JSON.stringify(next))
  }, [pathname, search])
  return null
}

/** Where Back goes and what it says: the screen before this one, or `fallback` when the page was opened directly. */
export function usePreviousScreen(fallback: { to: string; label: string }) {
  const { pathname } = useLocation()
  const previous = load().previous
  if (!previous || pathOf(previous) === pathname) return fallback
  return { to: previous, label: labelOf(previous) }
}

function labelOf(href: string): string {
  const [path, query] = href.split("?")
  const parts = path.split("/").filter(Boolean)
  const method = new URLSearchParams(query).get("method") as IngestionMethod | null
  if (parts[0] === "ingestion")
    return method && METHOD_TITLE[method] ? `Back to ${METHOD_TITLE[method]}` : "Back to ingestion"
  if (parts[0] === "pipelines" && parts[1] && parts[1] !== "new") return `Back to ${decodeURIComponent(parts[1])}`
  if (parts[0] === "runs" && parts[1]) return `Back to run ${parts[1]}`
  const names: Record<string, string> = {
    pipelines: "pipelines",
    runs: "runs",
    alerts: "alerts",
    catalog: "the catalog",
    sql: "the SQL editor",
    workspace: "the workspace",
  }
  return names[parts[0]] ? `Back to ${names[parts[0]]}` : "Back"
}
