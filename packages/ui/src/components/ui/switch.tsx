import * as React from "react"

import { cn } from "../../lib/utils"

/** An on/off switch (a button with role="switch"); `onCheckedChange` gets the new state. */
function Switch({
  checked,
  onCheckedChange,
  className,
  size = "default",
  ...props
}: Omit<React.ComponentProps<"button">, "onChange"> & {
  checked: boolean
  onCheckedChange?: (checked: boolean) => void
  size?: "default" | "sm"
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      data-slot="switch"
      data-state={checked ? "checked" : "unchecked"}
      onClick={() => onCheckedChange?.(!checked)}
      className={cn(
        "relative inline-flex shrink-0 items-center rounded-full border border-transparent transition-colors outline-none",
        "focus-visible:ring-ring/50 focus-visible:ring-[3px] disabled:cursor-not-allowed disabled:opacity-50",
        checked ? "bg-primary" : "bg-input dark:bg-input/80",
        size === "sm" ? "h-4 w-7" : "h-5 w-9",
        className,
      )}
      {...props}
    >
      <span
        className={cn(
          "bg-background pointer-events-none block rounded-full shadow-sm ring-0 transition-transform",
          size === "sm" ? "size-3" : "size-4",
          checked ? (size === "sm" ? "translate-x-3.5" : "translate-x-4.5") : "translate-x-0.5",
        )}
      />
    </button>
  )
}

export { Switch }
