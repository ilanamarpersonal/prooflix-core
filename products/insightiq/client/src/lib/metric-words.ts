import { filterWords } from "@/components/object-assist-panel"
import type { Metric } from "@/lib/types"

const AGG_WORDS: Record<Metric["agg"], string> = {
  count: "count",
  count_distinct: "distinct count of",
  sum: "sum of",
  avg: "average of",
  min: "minimum of",
  max: "maximum of",
  ratio: "ratio",
}

/** A metric's formula in words: "sum of balance where balance > 20000", "big_accounts ÷ accounts" */
export function metricWords(m: Metric, type: string) {
  if (m.agg === "ratio") return `${m.numerator || "?"} ÷ ${m.denominator || "?"}`
  const what = m.agg === "count" ? `count of ${type}` : `${AGG_WORDS[m.agg]} ${m.property || "?"}`
  return m.filters?.length ? `${what} where ${filterWords(m.filters)}` : what
}

/** How a metric is shown: "money, ILS", "percent", "number" */
export function shownAs(m: Metric) {
  const f = m.format === "currency" ? "money" : (m.format ?? "number")
  return [f, m.unit].filter(Boolean).join(", ")
}
