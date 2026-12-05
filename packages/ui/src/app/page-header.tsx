import { useRef, type ReactNode } from "react"
import { Link } from "react-router"
import { ArrowLeft } from "lucide-react"

import { IconTile } from "../components/icon-tile"
import { Button } from "../components/ui/button"
import { useBack, useNameScreen } from "./screen-history"
import { useCurrentSection } from "./sections"

export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
  back,
  screenName,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
  eyebrow?: ReactNode
  /** where Back goes when there is no screen before this one (opened directly); false: no Back on this page */
  back?: { to: string; label: string } | false
  /** what the next screen's Back calls this one, when the title alone doesn't tell it apart (a run: "run 1a2b…") */
  screenName?: string
}) {
  const heading = useRef<HTMLHeadingElement>(null)
  // the title names this screen for the next one's Back ("Back to Database CDC"), badges left out
  useNameScreen(() => {
    if (screenName) return screenName
    const copy = heading.current?.cloneNode(true) as HTMLElement | undefined
    copy?.querySelectorAll("[data-slot=badge]").forEach((b) => b.remove())
    return copy?.textContent
  })
  const previous = useBack(back || null)
  return (
    <>
      {back !== false && previous && (
        <Button variant="ghost" size="sm" className="text-muted-foreground -ml-2 mb-3 max-w-full self-start" asChild>
          <Link to={previous.to}>
            <ArrowLeft /> <span className="truncate">{previous.label}</span>
          </Link>
        </Button>
      )}
      <PageHeaderBody title={title} description={description} actions={actions} eyebrow={eyebrow} heading={heading} />
    </>
  )
}

function PageHeaderBody({
  title,
  description,
  actions,
  eyebrow,
  heading,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
  eyebrow?: ReactNode
  heading: React.RefObject<HTMLHeadingElement | null>
}) {
  // the tab this page belongs to: its coloured tile, as in the menu, goes before the title
  const section = useCurrentSection()
  return (
    // the buttons sit beside the title while there is room for both, else they move below it
    <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-[min(100%,18rem)] flex-1 items-start gap-3">
        {section && (
          <IconTile icon={section.icon} color={section.color} className="mt-0.5 size-7 rounded-md [&>svg]:size-4" />
        )}
        <div className="min-w-0">
          {eyebrow && <div className="text-muted-foreground mb-1 text-sm">{eyebrow}</div>}
          <h1 ref={heading} className="truncate text-2xl font-semibold tracking-tight">
            {title}
          </h1>
          {description && <p className="text-muted-foreground mt-1 text-sm">{description}</p>}
        </div>
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>}
    </div>
  )
}
