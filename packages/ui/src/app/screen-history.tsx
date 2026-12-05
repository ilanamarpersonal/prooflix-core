import { createContext, useContext, useLayoutEffect, useSyncExternalStore, type ReactNode } from "react"
import { useLocation, useNavigationType } from "react-router"

/**
 * The screens visited in this browser tab, so every page can go back to the one before it.
 *
 * A screen is a path (a product may count some query values as their own screen, see `screenKey`); a change of any
 * other query value (a selected task, a tab) stays on the same screen and only updates where Back returns to.
 * Visiting a screen already in the list cuts the list back to it, so Back never goes round in circles; a redirect
 * replaces the screen it came from.
 * Each screen's name is its page title (`PageHeader`), read when it is shown. Kept in sessionStorage per product.
 */

export type ScreenKey = (pathname: string, search: string) => string
type Entry = { key: string; href: string; title: string | null }

const MAX = 30
const listeners = new Set<() => void>()
let storageKey = "prooflix-screens"
let stack: Entry[] = []

function load(key: string) {
  storageKey = key
  try {
    stack = JSON.parse(sessionStorage.getItem(key) ?? "[]") as Entry[]
  } catch {
    stack = []
  }
}

function save(next: Entry[]) {
  stack = next.slice(-MAX)
  sessionStorage.setItem(storageKey, JSON.stringify(stack))
  listeners.forEach((l) => l())
}

const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => listeners.delete(l)
}

const byPath: ScreenKey = (pathname) => pathname
const ScreenKeyContext = createContext<ScreenKey>(byPath)

/** Records each screen shown; ProductApp renders it once, around the product's pages. */
export function ScreenHistory({
  productId,
  screenKey = byPath,
  children,
}: {
  productId: string
  screenKey?: ScreenKey
  children: ReactNode
}) {
  const { pathname, search } = useLocation()
  const navigation = useNavigationType()
  if (storageKey !== `prooflix-screens-${productId}`) load(`prooflix-screens-${productId}`)
  // runs after the new page's own layout effects (children first), so the page names its screen on the
  // render that follows this save (useBack re-renders it)
  useLayoutEffect(() => {
    const key = screenKey(pathname, search)
    const href = pathname + search
    const at = stack.findIndex((e) => e.key === key)
    if (at === stack.length - 1 && at >= 0) {
      if (stack[at].href !== href) save(stack.map((e, i) => (i === at ? { ...e, href } : e)))
    } else if (at >= 0) save([...stack.slice(0, at), { ...stack[at], href }])
    // a redirect or replace (a start address sending on to the first tab) takes the place of the screen it left
    else if (navigation === "REPLACE" && stack.length) save([...stack.slice(0, -1), { key, href, title: null }])
    else save([...stack, { key, href, title: null }])
  }, [pathname, search, screenKey, navigation])
  return <ScreenKeyContext.Provider value={screenKey}>{children}</ScreenKeyContext.Provider>
}

/** Names the current screen (its page title) for the Back button of the screen after it. */
export function useNameScreen(title: () => string | null | undefined) {
  const screenKey = useContext(ScreenKeyContext)
  const { pathname, search } = useLocation()
  useLayoutEffect(() => {
    const name = title()?.trim()
    const key = screenKey(pathname, search)
    const at = stack.findIndex((e) => e.key === key)
    if (name && at >= 0 && stack[at].title !== name) save(stack.map((e, i) => (i === at ? { ...e, title: name } : e)))
  })
}

/** Where Back goes and what it says: the screen before this one, else `fallback` (or nothing). */
export function useBack(fallback?: { to: string; label: string } | null): { to: string; label: string } | null {
  const entries = useSyncExternalStore(subscribe, () => stack)
  const screenKey = useContext(ScreenKeyContext)
  const { pathname, search } = useLocation()
  const key = screenKey(pathname, search)
  const at = entries.findIndex((e) => e.key === key)
  const previous = at > 0 ? entries[at - 1] : null
  if (previous) return { to: previous.href, label: `Back to ${previous.title ?? nameOf(previous.href)}` }
  return fallback ?? null
}

/** A screen not yet named: the last part of its path ("/runs/abc" → "abc"). */
function nameOf(href: string) {
  const last = href.split("?")[0].split("/").filter(Boolean).pop()
  return last ? decodeURIComponent(last) : "the start page"
}
