import { useEffect, useMemo, useState, type ReactNode } from "react"
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router"
import { ArrowLeft, ArrowRight, Boxes, ChevronRight, Loader2, Network, Search, Zap } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { FnLabel, FunctionColumnsPicker, showFn, useFunctionColumns } from "@/components/function-columns"
import { LayerBadge, show, TypeAvatar, useDebounced } from "@/components/ontology-ui"
import { useHistory, useLinked, useObject, useObjectTypes, useRunAction, useSearch, useSuggest } from "@/lib/api"
import type { Action, ObjectFunction, ObjectLink, OntologyObject, PublishedType } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"
import { ObjectAssistPanel } from "@/components/object-assist-panel"
import { FunctionActions, FunctionDialog, FunctionValues } from "@/components/object-functions"
import { ObjectsNav } from "@/pages/sets-page"

const objectPath = (o: OntologyObject) => `/objects/${o.type}/${encodeURIComponent(o.pk ?? "")}`

/** The Objects tab: one search box over every published type, results grouped by type. */
export function ObjectsPage() {
  const [params, setParams] = useSearchParams()
  const type = params.get("type") ?? undefined
  const [text, setText] = useState(params.get("q") ?? "")
  const typed = useDebounced(text, 300)
  // Enter or the Search button searches at once instead of waiting for the typing pause
  const [submitted, setSubmitted] = useState<string | null>(null)
  const q = submitted !== null && submitted === text ? submitted : typed
  const quick = useDebounced(text, 120)
  const suggest = useSuggest(quick)
  const [suggestOpen, setSuggestOpen] = useState(false)
  const types = useObjectTypes()
  const search = useSearch(q, type)
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setSuggestOpen(false)
    if (q === text) search.refetch()
    else setSubmitted(text)
  }
  const byName = useMemo(() => new Map((types.data ?? []).map((t) => [t.api_name, t])), [types.data])
  // the search text goes in the address too, so Back from an object (or a shared link) returns to the same results
  useEffect(() => {
    setParams(
      (prev) => {
        if ((prev.get("q") ?? "") === q.trim()) return prev
        const next = new URLSearchParams(prev)
        if (q.trim()) next.set("q", q.trim())
        else next.delete("q")
        return next
      },
      { replace: true },
    )
  }, [q, setParams])
  const setType = (t?: string) => {
    const next = new URLSearchParams(params)
    if (t) next.set("type", t)
    else next.delete("type")
    setParams(next, { replace: true })
  }

  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title="Objects"
        description="Search the published object types: customers, accounts, anything the object model defines. Open an object to see its properties and follow its links."
        actions={<ObjectsNav active="search" />}
      />
      {types.error && <ErrorAlert title="The object types can't be read" error={types.error} />}
      {types.data && types.data.length === 0 ? (
        <Card>
          <CardContent className="grid justify-items-center gap-3 py-14 text-center">
            <span className="bg-muted flex size-14 items-center justify-center rounded-full">
              <Boxes className="text-muted-foreground size-7" />
            </span>
            <h2 className="text-lg font-semibold">Nothing to explore yet</h2>
            <p className="text-muted-foreground max-w-md text-sm">
              Object types appear here once they are published in the Object Model tab.
            </p>
            <Button variant="outline" asChild>
              <Link to="/ontology">
                <Network /> Go to the Object Model
              </Link>
            </Button>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 @3xl/main:grid-cols-[14rem_1fr]">
          <div className="grid content-start gap-1">
            <div className="text-muted-foreground mb-1 px-2 text-xs font-semibold tracking-wide uppercase">Types</div>
            <FacetButton active={!type} onClick={() => setType(undefined)}>
              <Boxes className="size-4" /> All types
            </FacetButton>
            {(types.data ?? []).map((t) => (
              <FacetButton key={t.api_name} active={type === t.api_name} onClick={() => setType(t.api_name)}>
                <TypeAvatar name={t.api_name} size="sm" />
                <span className="min-w-0 flex-1 truncate">{t.plural || t.api_name}</span>
                <LayerBadge layer={t.source.layer} short className="px-1.5" />
              </FacetButton>
            ))}
          </div>
          <div className="grid content-start gap-4">
            <form role="search" onSubmit={submit} className="flex items-start gap-2">
              <div className="relative min-w-0 flex-1">
                <Search className="text-muted-foreground absolute top-3 left-3 size-4" />
                <Input
                  autoFocus
                  className="h-10 pl-9 text-base"
                  placeholder={type ? `Search ${byName.get(type)?.plural || type}…` : "Search every object…"}
                  value={text}
                  onChange={(e) => {
                    setText(e.target.value)
                    setSuggestOpen(true)
                  }}
                  onFocus={() => setSuggestOpen(true)}
                  onBlur={() => setTimeout(() => setSuggestOpen(false), 150)}
                  onKeyDown={(e) => e.key === "Escape" && setSuggestOpen(false)}
                  role="combobox"
                  aria-expanded={suggestOpen && (suggest.data?.length ?? 0) > 0}
                />
                {suggestOpen && (suggest.data?.length ?? 0) > 0 && (
                  <ul
                    role="listbox"
                    className="bg-popover absolute inset-x-0 top-11 z-20 overflow-hidden rounded-lg border shadow-lg"
                  >
                    {suggest.data!.map((x) => (
                      <li key={x.type + x.pk}>
                        <Link
                          to={`/objects/${x.type}/${encodeURIComponent(x.pk)}`}
                          className="hover:bg-accent flex items-center gap-3 px-3 py-2 text-sm"
                        >
                          <TypeAvatar name={x.title || x.pk} size="sm" />
                          <span className="min-w-0 flex-1 truncate font-medium">{x.title || x.pk}</span>
                          <span className="text-muted-foreground text-xs">
                            {byName.get(x.type)?.plural || x.type} · <span className="font-mono">{x.pk}</span>
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <Button type="submit" className="h-10 px-4" disabled={!text.trim()} title="Search (Enter)">
                {search.isFetching ? <Loader2 className="animate-spin" /> : <Search />}
                Search
              </Button>
            </form>
            {search.error && <ErrorAlert title="The search failed" error={search.error} />}
            {search.data && <MatchSummary groups={search.data.groups} q={q} byName={byName} />}
            {search.isLoading && <Skeleton className="h-64" />}
            {search.data?.groups.map((g) => {
              const t = byName.get(g.type)
              if (!t || (!type && g.objects.length === 0 && !g.error)) return null
              return (
                <Card key={g.type}>
                  <CardHeader className="flex flex-row items-center gap-3">
                    <TypeAvatar name={t.api_name} size="sm" />
                    <CardTitle className="text-sm">{t.plural || t.api_name}</CardTitle>
                    {typeof g.total === "number" && (
                      <Badge variant="secondary" className="tabular-nums" title="Objects that match the search">
                        {matches(g.total)}
                      </Badge>
                    )}
                    <LayerBadge layer={t.source.layer} />
                    {g.engine === "index" ? (
                      <span
                        className="flex items-center gap-1 text-xs text-violet-700 dark:text-violet-300"
                        title="Searched in the fast-search index"
                      >
                        <Zap className="size-3" /> fast search
                      </span>
                    ) : (
                      g.note && (
                        <span className="text-status-cancelled text-xs" title={g.note}>
                          index unavailable: searched the lake
                        </span>
                      )
                    )}
                    {!type && g.more && (
                      <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setType(t.api_name)}>
                        More <ArrowRight />
                      </Button>
                    )}
                  </CardHeader>
                  <CardContent>
                    {g.error && <ErrorAlert title={`${t.api_name} can't be read`} error={new Error(g.error)} />}
                    {g.objects.length === 0 && !g.error && <p className="text-muted-foreground text-sm">No match</p>}
                    <ResultList objects={g.objects} type={t} />
                    {type && g.more && (
                      <p className="text-muted-foreground mt-2 text-xs">
                        Showing the first {g.objects.length.toLocaleString()}
                        {typeof g.total === "number" && ` of ${g.total.toLocaleString()}`}: search to narrow it down.
                      </p>
                    )}
                  </CardContent>
                </Card>
              )
            })}
            {search.data && !type && search.data.groups.every((g) => g.objects.length === 0) && (
              <p className="text-muted-foreground text-sm">Nothing matches “{q}”.</p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

const matches = (n: number) => `${n.toLocaleString()} ${n === 1 ? "match" : "matches"}`

/** Above the results: how many objects match in all, and how many of each type. */
function MatchSummary({
  groups,
  q,
  byName,
}: {
  groups: { type: string; total?: number | null; error: string | null }[]
  q: string
  byName: Map<string, PublishedType>
}) {
  const counted = groups.filter((g) => typeof g.total === "number")
  if (counted.length === 0) return null
  const sum = counted.reduce((n, g) => n + (g.total ?? 0), 0)
  const partial = counted.length < groups.length
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm" aria-live="polite">
      <span>
        <span className="text-lg font-semibold tabular-nums">
          {partial && "at least "}
          {sum.toLocaleString()}
        </span>{" "}
        <span className="text-muted-foreground">
          {sum === 1 ? "object matches" : "objects match"}
          {q.trim() ? (
            <>
              {" "}
              “<span className="text-foreground">{q.trim()}</span>”
            </>
          ) : (
            " (no search text: every object)"
          )}
        </span>
      </span>
      {groups.length > 1 && (
        <span className="text-muted-foreground text-xs">
          {counted
            .filter((g) => (g.total ?? 0) > 0)
            .map((g) => `${byName.get(g.type)?.plural || g.type} ${(g.total ?? 0).toLocaleString()}`)
            .join(" · ")}
        </span>
      )}
    </div>
  )
}

function FacetButton({
  active,
  onClick,
  children,
}: {
  active: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm",
        active ? "bg-accent font-medium" : "hover:bg-accent/50 text-muted-foreground",
      )}
    >
      {children}
    </button>
  )
}

/** A type's search results, with the read functions picked as columns shown on each row (computed for these). */
function ResultList({ objects, type }: { objects: OntologyObject[]; type: PublishedType }) {
  const [picked, setPicked] = useState<string[]>([])
  const keys = useMemo(() => objects.map((o) => String(o.pk)), [objects])
  const fc = useFunctionColumns("objects", type.api_name, keys, picked)
  return (
    <>
      {fc.available.length > 0 && objects.length > 0 && (
        <div className="-mt-2 mb-1 flex justify-end">
          <FunctionColumnsPicker available={fc.available} picked={picked} onChange={setPicked} />
        </div>
      )}
      <ul className="divide-y">
        {objects.map((o) => (
          <ObjectRow key={o.pk} obj={o} type={type}>
            {fc.shown.map((f) => {
              const row = fc.values[String(o.pk)]
              return (
                <span
                  key={f.name}
                  className={cn("text-right text-xs", fc.loading && "opacity-60")}
                  title={fc.errors[f.name] ?? f.description}
                >
                  <span className="text-muted-foreground block">
                    <FnLabel f={f} />
                  </span>
                  <span className="font-medium tabular-nums">
                    {row && f.name in row ? showFn(row[f.name]) : fc.errors[f.name] ? "⚠" : "…"}
                  </span>
                </span>
              )
            })}
          </ObjectRow>
        ))}
      </ul>
    </>
  )
}

function ObjectRow({ obj, type, children }: { obj: OntologyObject; type: PublishedType; children?: ReactNode }) {
  const extra = type.properties.filter((p) => p.api_name !== type.title && p.api_name !== type.primary_key).slice(0, 3)
  return (
    <li>
      <Link to={objectPath(obj)} className="hover:bg-accent/40 -mx-2 flex items-center gap-3 rounded-md px-2 py-2">
        <TypeAvatar name={show(obj.title)} size="sm" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{show(obj.title)}</span>
          <span className="text-muted-foreground block truncate text-xs">
            <span className="font-mono">{obj.pk}</span>
            {extra.map((p) => (
              <span key={p.api_name}>
                {" · "}
                {show(obj.properties[p.api_name])}
              </span>
            ))}
          </span>
        </span>
        {children}
        <ChevronRight className="text-muted-foreground size-4" />
      </Link>
    </li>
  )
}

/** The object page, fresh for every object (so the chosen tab and link don't carry over). */
export function ObjectRoute() {
  const { type, pk } = useParams()
  return (
    <>
      <ObjectAssistPanel context={`the ${type} object with key ${pk}`} object={{ type: type!, pk: pk! }} />
      <ObjectPage key={`${type}/${pk}`} />
    </>
  )
}

/** One object: its properties and its links, both ways. */
function ObjectPage() {
  const { type = "", pk = "" } = useParams()
  const navigate = useNavigate()
  const obj = useObject(type, pk)
  const types = useObjectTypes()
  const def = types.data?.find((t) => t.api_name === type)
  const [tab, setTab] = useState<"properties" | "links" | "history">("properties")
  const [acting, setActing] = useState<string | null>(null)
  const [fnRun, setFnRun] = useState<ObjectFunction | null>(null)
  const [link, setLink] = useState<string | null>(null)
  const links = obj.data?.links ?? []
  const current = link ?? links.find((l) => (l.count ?? 0) > 0)?.name ?? links[0]?.name ?? null
  const location = useLocation()
  // opened from the search (or another object): go back to it as it was; opened from a link: the Objects tab
  const back = () => (location.key !== "default" ? navigate(-1) : navigate("/objects"))

  if (obj.error) return <ErrorAlert title="The object can't be opened" error={obj.error} />
  if (obj.isLoading || !obj.data) return <Skeleton className="h-96" />
  const o = obj.data.object
  const keyProps = (def?.properties ?? []).filter((p) => p.api_name !== def?.title && !p.sensitive).slice(0, 4)

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
        <Button variant="outline" size="sm" onClick={back} title="Back to the search results">
          <ArrowLeft />
          Back to objects
        </Button>
        <nav aria-label="Breadcrumb" className="text-muted-foreground flex items-center gap-1">
          <Link to="/objects" className="hover:text-foreground underline-offset-4 hover:underline">
            Objects
          </Link>
          <ChevronRight className="size-3.5" />
          <Link
            to={`/objects?type=${encodeURIComponent(type)}`}
            className="hover:text-foreground underline-offset-4 hover:underline"
          >
            {def?.plural || type}
          </Link>
          <ChevronRight className="size-3.5" />
          <span className="text-foreground max-w-[16rem] truncate">{show(obj.data.object.title)}</span>
        </nav>
      </div>
      <div className="mb-6 flex flex-wrap items-center gap-4">
        <TypeAvatar name={show(o.title)} size="lg" />
        {/* at least 16rem (or the whole row) for the title, so the key properties wrap below it instead of over it */}
        <div className="min-w-[min(100%,16rem)] flex-1">
          <h1 className="truncate text-2xl font-semibold tracking-tight">{show(o.title)}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <code className="text-muted-foreground text-xs">
              {type}:{o.pk}
            </code>
            <LayerBadge layer={obj.data.layer} />
            <span className="text-muted-foreground font-mono text-xs">{obj.data.table}</span>
          </div>
        </div>
        <dl className="flex flex-wrap gap-6">
          {keyProps.map((p) => (
            <div key={p.api_name}>
              <dt className="text-muted-foreground text-xs">{p.label || p.api_name}</dt>
              <dd className="font-semibold">
                {show(o.properties[p.api_name])}
                {p.unit && <span className="text-muted-foreground ml-1 text-xs font-normal">{p.unit}</span>}
              </dd>
            </div>
          ))}
        </dl>
        <div className="flex flex-wrap gap-2 empty:hidden">
          {def?.actions
            ?.filter((a) => def.my_actions.includes(a.api_name))
            .map((a) => (
              <Button key={a.api_name} variant="outline" onClick={() => setActing(a.api_name)}>
                <Zap /> {a.label || a.api_name}
              </Button>
            ))}
          <FunctionActions type={type} onRun={setFnRun} />
        </div>
      </div>
      {obj.data.database_error && (
        <div className="mb-4">
          <ErrorAlert
            title="Changes made by actions can't be shown right now"
            error={new Error(obj.data.database_error)}
          />
        </div>
      )}
      <FunctionValues type={type} pk={pk} />
      {fnRun && <FunctionDialog fn={fnRun} type={type} pk={pk} onClose={() => setFnRun(null)} />}
      {acting && def && (
        <ActionDialog
          type={def}
          obj={o}
          action={def.actions!.find((a) => a.api_name === acting)!}
          onClose={() => setActing(null)}
        />
      )}
      <div className="mb-4 flex gap-1 border-b">
        {(["properties", "links", "history"] as const).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm capitalize",
              tab === t ? "border-violet-500 font-semibold" : "text-muted-foreground border-transparent",
            )}
          >
            {t}
            {t === "links" && ` (${links.length})`}
          </button>
        ))}
      </div>
      {tab === "properties" ? (
        <Card>
          <CardContent>
            <table className="w-full text-sm">
              <tbody>
                {(def?.properties ?? []).map((p) => (
                  <tr key={p.api_name} className="border-b last:border-0">
                    <td className="w-56 py-2 pr-4 align-top">
                      <div className="font-medium">{p.label || p.api_name}</div>
                      {p.description && <div className="text-muted-foreground text-xs">{p.description}</div>}
                    </td>
                    <td className="py-2 align-top">
                      {show(o.properties[p.api_name])}
                      {p.unit && <span className="text-muted-foreground ml-1 text-xs">{p.unit}</span>}
                      {p.sensitive && (
                        <Badge variant="outline" className="ml-2">
                          sensitive
                        </Badge>
                      )}
                      {o.edited?.[p.api_name] && (
                        <Badge
                          variant="secondary"
                          className="ml-2"
                          title={`Changed by ${o.edited[p.api_name]!.by ?? "someone"} (${o.edited[p.api_name]!.action}) at ${o.edited[p.api_name]!.at}`}
                        >
                          <Zap /> edited
                        </Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      ) : tab === "history" ? (
        <History type={type} pk={pk} def={def} />
      ) : links.length === 0 ? (
        <p className="text-muted-foreground text-sm">This type has no links.</p>
      ) : (
        <div className="grid gap-4 @3xl/main:grid-cols-[16rem_1fr]">
          <div className="grid content-start gap-1">
            {links.map((l) => (
              <button
                key={l.name}
                type="button"
                onClick={() => setLink(l.name)}
                className={cn(
                  "flex items-center gap-2 rounded-md px-2 py-2 text-left text-sm",
                  current === l.name ? "bg-accent font-medium" : "hover:bg-accent/50",
                )}
              >
                <TypeAvatar name={l.target} size="sm" />
                <span className="min-w-0 flex-1 truncate">
                  {l.name} <span className="text-muted-foreground">→ {l.target}</span>
                </span>
                <Badge variant="secondary">{l.count ?? 0}</Badge>
              </button>
            ))}
          </div>
          {current && (
            <LinkedObjects type={type} pk={pk} link={links.find((l) => l.name === current)!} onOpen={navigate} />
          )}
        </div>
      )}
    </div>
  )
}

function LinkedObjects({
  type,
  pk,
  link,
  onOpen,
}: {
  type: string
  pk: string
  link: ObjectLink
  onOpen: (path: string) => void
}) {
  const linked = useLinked(type, pk, link.name)
  const types = useObjectTypes()
  const target = types.data?.find((t) => t.api_name === link.target)
  const cols = (target?.properties ?? []).filter((p) => p.api_name !== target?.title).slice(0, 4)
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center gap-2">
        <CardTitle className="text-sm">
          {link.name} → {link.target}
        </CardTitle>
        {linked.data && <LayerBadge layer={linked.data.layer} />}
        <span className="text-muted-foreground text-xs">{link.count ?? 0} linked</span>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {linked.error && <ErrorAlert title="The linked objects can't be read" error={linked.error} />}
        {linked.isLoading ? (
          <Skeleton className="h-32" />
        ) : (linked.data?.objects.length ?? 0) === 0 ? (
          <p className="text-muted-foreground text-sm">No linked objects</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                <th className="pb-2 font-medium">{target?.title ?? "title"}</th>
                {cols.map((p) => (
                  <th key={p.api_name} className="pb-2 font-medium">
                    {p.label || p.api_name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {linked.data!.objects.map((o) => (
                <tr
                  key={o.pk}
                  className="hover:bg-accent/40 cursor-pointer border-t"
                  onClick={() => onOpen(objectPath(o))}
                >
                  <td className="py-2 pr-3 font-medium text-violet-700 dark:text-violet-300">{show(o.title)}</td>
                  {cols.map((p) => (
                    <td key={p.api_name} className="py-2 pr-3">
                      {show(o.properties[p.api_name])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {linked.data?.more && <p className="text-muted-foreground mt-2 text-xs">Showing the first 50.</p>}
      </CardContent>
    </Card>
  )
}

/** Run an action on one object: its parameters (with choices), a reason, then the changed object. */
function ActionDialog({
  type,
  obj,
  action,
  onClose,
}: {
  type: PublishedType
  obj: OntologyObject
  action: Action
  onClose: () => void
}) {
  const run = useRunAction(type.api_name, obj.pk ?? "")
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      action.parameters.map((x) => [x.property, String(obj.properties[x.property] ?? "").replace("••••", "")]),
    ),
  )
  const [reason, setReason] = useState("")
  const missing =
    action.parameters.some((x) => x.required !== false && !values[x.property]?.trim()) ||
    (action.require_reason !== false && !reason.trim())
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <Card role="dialog" aria-modal className="w-full max-w-md" onClick={(e) => e.stopPropagation()}>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Zap className="size-4 text-violet-500" /> {action.label || action.api_name}
          </CardTitle>
          <p className="text-muted-foreground text-sm">
            {action.description || `On ${type.api_name} ${show(obj.title)}`}. The change is recorded and audited; the
            table itself is not written.
          </p>
        </CardHeader>
        <CardContent className="grid gap-4">
          {action.parameters.map((x) => {
            const p = type.properties.find((q) => q.api_name === x.property)
            return (
              <label key={x.property} className="grid gap-1.5 text-sm">
                <span className="font-medium">
                  {x.label || p?.label || x.property}
                  {x.required !== false && <span className="text-status-failed"> *</span>}
                  <span className="text-muted-foreground ml-2 text-xs font-normal">
                    now: {show(obj.properties[x.property])}
                  </span>
                </span>
                {x.choices?.length ? (
                  <select
                    className="border-input bg-background h-9 rounded-md border px-2 text-sm"
                    value={values[x.property] ?? ""}
                    onChange={(e) => setValues({ ...values, [x.property]: e.target.value })}
                  >
                    <option value="">Choose…</option>
                    {x.choices.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                ) : (
                  <Input
                    value={values[x.property] ?? ""}
                    onChange={(e) => setValues({ ...values, [x.property]: e.target.value })}
                  />
                )}
              </label>
            )
          })}
          <label className="grid gap-1.5 text-sm">
            <span className="font-medium">
              Reason{action.require_reason !== false && <span className="text-status-failed"> *</span>}
            </span>
            <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why" />
          </label>
          {run.error && <ErrorAlert title="Not applied" error={run.error} />}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button
              disabled={missing}
              loading={run.isPending}
              onClick={() =>
                run.mutate(
                  {
                    action: action.api_name,
                    values: Object.fromEntries(action.parameters.map((x) => [x.property, values[x.property] ?? ""])),
                    reason,
                  },
                  { onSuccess: onClose },
                )
              }
            >
              <Zap /> Apply
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

/** The actions applied to one object, newest first. */
function History({ type, pk, def }: { type: string; pk: string; def?: PublishedType }) {
  const history = useHistory(type, pk, true)
  if (history.isLoading) return <Skeleton className="h-32" />
  if (history.error) return <ErrorAlert title="The history can't be read" error={history.error} />
  if (!history.data?.available)
    return (
      <p className="text-muted-foreground text-sm">
        {history.data?.error
          ? `The history can't be read: ${history.data.error}`
          : "No history: actions and their history need the object model's database."}
      </p>
    )
  if (history.data.runs.length === 0)
    return <p className="text-muted-foreground text-sm">No action has changed this object yet.</p>
  const label = (name: string) => def?.actions?.find((a) => a.api_name === name)?.label || name
  return (
    <ol className="relative grid gap-4 border-l pl-6">
      {history.data.runs.map((r) => (
        <li key={r.run} className="relative">
          <span className="absolute top-1 -left-[1.95rem] flex size-5 items-center justify-center rounded-full bg-violet-500 text-white">
            <Zap className="size-3" />
          </span>
          <div className="text-sm">
            <span className="font-semibold">{label(r.action)}</span>
            <span className="text-muted-foreground">
              {" "}
              by {r.by ?? "(users off)"} · {formatDateTime(r.at)}
            </span>
          </div>
          <div className="mt-1 flex flex-wrap gap-1.5">
            {Object.entries(r.values).map(([k, v]) => (
              <Badge key={k} variant="outline">
                {k} → {show(v)}
              </Badge>
            ))}
          </div>
          {r.reason && <p className="text-muted-foreground mt-1 text-sm italic">“{r.reason}”</p>}
        </li>
      ))}
    </ol>
  )
}
