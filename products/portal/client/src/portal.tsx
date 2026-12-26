import { useEffect, useMemo, useRef, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { AlertTriangle, ArrowRight, Bell, Loader2, Search } from "lucide-react"

import { request } from "@prooflix/ui/app/request"
import { SCREENS } from "@prooflix/ui/app/screens"
import { visibleSections } from "@prooflix/ui/app/sections"
import { useAuthStatus, type AuthStatus } from "@prooflix/ui/auth/api"
import { LoginPage } from "@prooflix/ui/auth/login-page"
import { UserMenu } from "@prooflix/ui/auth/user-menu"
import { ErrorMessage } from "@prooflix/ui/components/error-message"
import { ProductIcon } from "@prooflix/ui/components/product-icon"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { ProductShell } from "@prooflix/ui/layout/product-shell"
import { PRODUCTS, productHref, type Product } from "@prooflix/ui/lib/products"
import { cn } from "@prooflix/ui/lib/utils"

/** The enterprise portal: sign-in, then always Home, with a tile for each product. */
export function Portal() {
  const auth = useAuthStatus()

  if (auth.isLoading)
    return (
      <div className="flex min-h-svh items-center justify-center">
        <Loader2 className="text-muted-foreground size-6 animate-spin" />
      </div>
    )
  if (auth.error || !auth.data)
    return (
      <div className="mx-auto max-w-lg p-6">
        <ErrorMessage title="Prooflix server is not reachable" error={auth.error ?? new Error("no answer")} />
      </div>
    )
  const { enabled, setup_needed, user } = auth.data
  if (enabled && !user) return <LoginPage setup={setup_needed} />
  return <Home status={auth.data} />
}

/** The home page's live figures (``/api/home``): only the products this user can open. */
interface HomeSummary {
  products: {
    ingestiq?: { runs: number; failed: number; running: number; last_finished: string | null }
    insightiq?: { types: number; searchable: number | null }
    monitoring?: { state: string | null; cpu: number | null; memory: number | null; alerts: number }
  }
  attention: { text: string; href: string; tone: "danger" | "warning" }[]
}

const greeting = (h: number) =>
  h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"

/** 580000000 → "580M", 7162122 → "7.2M", 3400 → "3.4K" */
function compact(n: number) {
  return new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n)
}

/** "12 min ago", "3 h ago", "2 days ago" */
function ago(iso: string) {
  const min = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (min < 1) return "just now"
  if (min < 60) return `${min} min ago`
  const h = Math.round(min / 60)
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`
}

function Home({ status }: { status: AuthStatus }) {
  const user = status.enabled ? status.user : null
  const mine = user ? user.visible_products : status.products
  const tabs = user ? user.visible_tabs : status.tabs
  const summary = useQuery({
    queryKey: ["home"],
    queryFn: () => request<HomeSummary>("/home"),
    enabled: mine.length > 0,
    refetchInterval: 60_000,
  })
  const attention = summary.data?.attention ?? []

  return (
    <ProductShell
      productId="portal"
      groups={[]}
      items={[]}
      onSelect={() => {}}
      products={mine}
      actions={user && <UserMenu user={user} />}
    >
      <div className="mx-auto grid max-w-5xl gap-6 py-4">
        <header
          className="grid gap-4 rounded-2xl border p-6"
          style={{
            backgroundImage: `linear-gradient(120deg, ${PRODUCTS.filter((p) =>
              ["ingestiq", "insightiq", "monitoring"].includes(p.id),
            )
              .map((p, i) => `color-mix(in srgb, ${p.color} 9%, transparent) ${i * 50}%`)
              .join(", ")})`,
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="grid gap-1">
              <h1 className="text-2xl font-semibold">
                {greeting(new Date().getHours())}
                {user ? `, ${user.username}` : ""}
              </h1>
              <p className="text-muted-foreground text-sm">
                {mine.length === 0
                  ? "No products have been given to your account yet."
                  : summary.isLoading
                    ? "Checking how everything is doing…"
                    : attention.length
                      ? `${attention.length} thing${attention.length > 1 ? "s" : ""} need${attention.length > 1 ? "" : "s"} a look.`
                      : "Everything's running."}
              </p>
            </div>
            {attention.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {attention.map((a) => (
                  <a
                    key={a.text}
                    href={a.href}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium hover:underline",
                      a.tone === "danger"
                        ? "bg-red-500/10 text-red-700 dark:text-red-400"
                        : "bg-amber-500/15 text-amber-800 dark:text-amber-300",
                    )}
                  >
                    {a.tone === "danger" ? <AlertTriangle className="size-3.5" /> : <Bell className="size-3.5" />}
                    {a.text}
                  </a>
                ))}
              </div>
            )}
          </div>
          {mine.length > 0 && <JumpTo tabs={tabs} products={mine} />}
        </header>

        <div className="grid auto-rows-fr gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PRODUCTS.filter((p) => p.id !== "portal" && p.id !== "settings").map((p) => (
            <ProductTile
              key={p.id}
              product={p}
              state={!status.products.includes(p.id) ? "soon" : mine.includes(p.id) ? "open" : "no-access"}
              summary={summary.data}
            />
          ))}
        </div>
        {/* Settings & Management: server settings and users, for those who have them (admins, the System tab) */}
        {status.products.includes("settings") && mine.includes("settings") && (
          <SettingsLink product={PRODUCTS.find((p) => p.id === "settings")!} />
        )}
        {user && mine.length === 0 && (
          <p className="text-muted-foreground text-sm">
            No products have been given to your account yet. Ask an admin to choose the tabs you can see.
          </p>
        )}
      </div>
    </ProductShell>
  )
}

/** Jump to any screen the user can open: type part of its name, pick it with ↑ ↓ and Enter. "/" or ⌘K focuses it. */
function JumpTo({ tabs, products }: { tabs: string[]; products: string[] }) {
  const [q, setQ] = useState("")
  const [active, setActive] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const screens = useMemo(
    () => visibleSections(SCREENS, tabs).filter((s) => products.includes(s.product)),
    [tabs, products],
  )
  const matches = q.trim()
    ? screens.filter((s) =>
        `${s.label} ${PRODUCTS.find((p) => p.id === s.product)?.name}`.toLowerCase().includes(q.trim().toLowerCase()),
      )
    : []
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement
      if (((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") || (e.key === "/" && !typing)) {
        e.preventDefault()
        input.current?.focus()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])
  const go = (i: number) => {
    const s = matches[i]
    if (s) window.location.href = productHref(s.product, s.home)
  }
  return (
    <div className="relative">
      <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
      <input
        ref={input}
        value={q}
        onChange={(e) => {
          setQ(e.target.value)
          setActive(0)
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") (e.preventDefault(), setActive((a) => Math.min(a + 1, matches.length - 1)))
          else if (e.key === "ArrowUp") (e.preventDefault(), setActive((a) => Math.max(a - 1, 0)))
          else if (e.key === "Enter") go(active)
          else if (e.key === "Escape") setQ("")
        }}
        aria-label="Jump to a screen"
        placeholder="Jump to a screen: SQL Editor, Objects, Pipelines, Notifications…"
        className="bg-background/80 focus-visible:ring-ring/50 h-11 w-full rounded-lg border pr-14 pl-9 text-sm shadow-xs outline-none focus-visible:ring-[3px]"
      />
      <kbd className="text-muted-foreground pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 rounded border px-1.5 text-[11px]">
        ⌘K
      </kbd>
      {matches.length > 0 && (
        <ul
          className="bg-popover absolute inset-x-0 top-full z-10 mt-1 grid gap-0.5 rounded-lg border p-1 shadow-lg"
          role="listbox"
        >
          {matches.slice(0, 8).map((s, i) => {
            const product = PRODUCTS.find((p) => p.id === s.product)!
            const Icon = s.icon
            return (
              <li key={s.id} role="option" aria-selected={i === active}>
                <a
                  href={productHref(s.product, s.home)}
                  onMouseEnter={() => setActive(i)}
                  className={cn("flex items-center gap-3 rounded-md px-3 py-2 text-sm", i === active && "bg-accent")}
                >
                  <Icon className="size-4" />
                  <span className="flex-1">{s.label}</span>
                  <span className="text-muted-foreground text-xs">{product.name}</span>
                </a>
              </li>
            )
          })}
        </ul>
      )}
      {q.trim() && matches.length === 0 && (
        <p className="text-muted-foreground mt-1 text-xs">No screen you can open matches "{q.trim()}".</p>
      )}
    </div>
  )
}

/** A figure on a tile: the number, then what it counts. */
function Figure({ value, label, tone }: { value: React.ReactNode; label: string; tone?: "danger" }) {
  return (
    <div className="grid gap-0.5">
      <span
        className={cn(
          "text-lg leading-none font-semibold tabular-nums",
          tone === "danger" && "text-red-600 dark:text-red-400",
        )}
      >
        {value}
      </span>
      <span className="text-muted-foreground text-xs">{label}</span>
    </div>
  )
}

function Meter({ label, value, color }: { label: string; value: number | null; color: string }) {
  return (
    <div className="grid gap-1">
      <div className="text-muted-foreground flex justify-between text-xs">
        <span>{label}</span>
        <span className="tabular-nums">{value === null ? "—" : `${value}%`}</span>
      </div>
      <div className="bg-muted h-1.5 overflow-hidden rounded-full">
        <div className="h-full rounded-full" style={{ width: `${Math.min(100, value ?? 0)}%`, background: color }} />
      </div>
    </div>
  )
}

/** A tile's live figures, when the server sent them (the user has a tab that shows them). */
function TileFigures({ product, summary }: { product: Product; summary?: HomeSummary }) {
  const p = summary?.products
  if (product.id === "ingestiq" && p?.ingestiq) {
    const r = p.ingestiq
    return (
      <div className="grid grid-cols-3 gap-2">
        <Figure value={r.runs} label="runs, 24 h" />
        <Figure value={r.failed} label="failed" tone={r.failed ? "danger" : undefined} />
        <Figure
          value={r.running ? `${r.running} now` : r.last_finished ? ago(r.last_finished) : "—"}
          label={r.running ? "running" : "last run"}
        />
      </div>
    )
  }
  if (product.id === "insightiq" && p?.insightiq) {
    const o = p.insightiq
    return (
      <div className="grid grid-cols-2 gap-2">
        <Figure value={o.types} label="object types" />
        <Figure value={o.searchable === null ? "—" : compact(o.searchable)} label="in fast search" />
      </div>
    )
  }
  if (product.id === "monitoring" && p?.monitoring) {
    const m = p.monitoring
    return (
      <div className="grid gap-2">
        <Meter label="CPU" value={m.cpu} color={product.color} />
        <Meter label="Memory" value={m.memory} color={product.color} />
      </div>
    )
  }
  return null
}

/** A product's tile: a link when the user can open it, with its live figures; otherwise why not. */
function ProductTile({
  product,
  state,
  summary,
}: {
  product: Product
  state: "open" | "soon" | "no-access"
  summary?: HomeSummary
}) {
  const open = state === "open"
  const body = (
    <>
      <div className="h-1" style={{ background: product.color }} />
      <div className="grid flex-1 content-start gap-4 p-5">
        <div className="flex items-center gap-3">
          <ProductIcon id={product.id} size={44} muted={state === "no-access"} />
          <span className="text-base font-semibold">{product.name}</span>
          {state === "soon" && (
            <Badge variant="outline" className="ml-auto">
              Coming soon
            </Badge>
          )}
          {state === "no-access" && (
            <Badge variant="outline" className="ml-auto">
              No access
            </Badge>
          )}
          {open && (
            <ArrowRight className="text-muted-foreground ml-auto size-4 transition-transform group-hover:translate-x-1" />
          )}
        </div>
        <p className="text-muted-foreground text-sm">{product.description}</p>
        {open && <TileFigures product={product} summary={summary} />}
      </div>
    </>
  )
  const tile = "bg-card text-card-foreground flex flex-col overflow-hidden rounded-xl border shadow-sm"
  return open ? (
    <a
      href={product.path}
      style={{ "--tile": product.color } as React.CSSProperties}
      className={cn(
        tile,
        "group transition-all hover:-translate-y-0.5 hover:border-[color-mix(in_srgb,var(--tile)_55%,transparent)] hover:shadow-md",
      )}
    >
      {body}
    </a>
  ) : (
    <div className={cn(tile, "opacity-60")} aria-disabled>
      {body}
    </div>
  )
}

/** The link to Settings & Management under the products: a row, set apart from the product tiles. */
function SettingsLink({ product }: { product: Product }) {
  return (
    <section className="grid gap-2" aria-label="Administration">
      <h2 className="text-muted-foreground text-xs font-medium tracking-wide uppercase">Administration</h2>
      <a
        href={product.path}
        className="group bg-card text-card-foreground hover:border-ring/60 flex items-center gap-4 rounded-xl border p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md"
      >
        <ProductIcon id={product.id} size={40} />
        <span className="grid min-w-0 flex-1 gap-0.5">
          <span className="font-semibold">{product.name}</span>
          <span className="text-muted-foreground text-sm">{product.description}</span>
        </span>
        <ArrowRight className="text-muted-foreground size-4 shrink-0 transition-transform group-hover:translate-x-1" />
      </a>
    </section>
  )
}
