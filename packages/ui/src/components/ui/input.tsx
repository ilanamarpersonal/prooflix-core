import * as React from "react"

import { cn } from "../../lib/utils"

/** The native value setter, so a filled-in suggestion reaches React's onChange like typing does. */
const setNativeValue = (el: HTMLInputElement, value: string) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(el, value)
  el.dispatchEvent(new Event("input", { bubbles: true }))
}

/**
 * A text box. With ``suggestion``, the empty box shows it greyed out (unless a placeholder is given) and Tab fills it
 * in, like an autocomplete; Tab again moves on. A trailing "…" marks a start to complete ("https://hooks.slack.com/…")
 * and isn't filled in.
 */
function Input({
  className,
  type,
  suggestion,
  placeholder,
  onKeyDown,
  ...props
}: React.ComponentProps<"input"> & { suggestion?: string }) {
  return (
    <input
      type={type}
      data-slot="input"
      placeholder={placeholder ?? (suggestion ? `${suggestion} (Tab)` : undefined)}
      onKeyDown={(e) => {
        const el = e.currentTarget
        if (suggestion && e.key === "Tab" && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey && !el.value) {
          e.preventDefault()
          setNativeValue(el, suggestion.replace(/…$/, ""))
        }
        onKeyDown?.(e)
      }}
      className={cn(
        "file:text-foreground placeholder:text-muted-foreground selection:bg-primary selection:text-primary-foreground dark:bg-input/30 border-input flex h-9 w-full min-w-0 rounded-md border bg-transparent px-3 py-1 text-base shadow-xs transition-[color,box-shadow] outline-none disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm",
        "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]",
        "aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive",
        className,
      )}
      {...props}
    />
  )
}

export { Input }
