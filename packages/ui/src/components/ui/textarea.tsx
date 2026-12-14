import * as React from "react"

import { cn } from "../../lib/utils"

/**
 * A text area. With ``suggestion``, the empty area shows it greyed out (unless a placeholder is given) and Tab fills
 * it in, like an autocomplete; Tab again moves on. Same as Input's.
 */
function Textarea({
  className,
  suggestion,
  placeholder,
  onKeyDown,
  ...props
}: React.ComponentProps<"textarea"> & { suggestion?: string }) {
  return (
    <textarea
      data-slot="textarea"
      placeholder={placeholder ?? (suggestion ? `${suggestion} (Tab)` : undefined)}
      onKeyDown={(e) => {
        const el = e.currentTarget
        if (suggestion && e.key === "Tab" && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey && !el.value) {
          e.preventDefault()
          // the native setter, so the filled-in text reaches React's onChange like typing does
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(el, suggestion)
          el.dispatchEvent(new Event("input", { bubbles: true }))
        }
        onKeyDown?.(e)
      }}
      className={cn(
        "border-input placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive dark:bg-input/30 flex field-sizing-content min-h-16 w-full rounded-md border bg-transparent px-3 py-2 text-base shadow-xs transition-[color,box-shadow] outline-none focus-visible:ring-[3px] disabled:cursor-not-allowed disabled:opacity-50 md:text-sm",
        className,
      )}
      {...props}
    />
  )
}

export { Textarea }
