import { useLayoutEffect, useRef, useState } from "react"

/**
 * Keeps a card within the window: its height ends at the window's bottom edge (less the page's padding), so the
 * page itself doesn't scroll and the card's own list does. On short windows (or small screens) it isn't limited.
 */
export function useFitToWindow<T extends HTMLElement>(bottom = 24, min = 320) {
  const ref = useRef<T>(null)
  const [height, setHeight] = useState<number | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => {
      const top = el.getBoundingClientRect().top + window.scrollY
      const room = window.innerHeight - top - bottom
      setHeight(room >= min ? room : null)
    }
    measure()
    window.addEventListener("resize", measure)
    const seen = new ResizeObserver(measure) // what is above it can change height (an error, the header wrapping)
    if (el.parentElement) seen.observe(el.parentElement)
    return () => {
      window.removeEventListener("resize", measure)
      seen.disconnect()
    }
  }, [bottom, min])
  return { ref, style: height ? { maxHeight: height } : undefined }
}
