import type { Resource } from "./types"

/** CPU in cores as Kubernetes shows it: 125m below one core, 1.25 cores above. */
export function formatCpu(cores: number): string {
  if (cores < 1) return `${Math.round(cores * 1000)}m`
  return `${cores.toFixed(2)} cores`
}

export function formatBytes(bytes: number): string {
  for (const [unit, size] of [
    ["TiB", 2 ** 40],
    ["GiB", 2 ** 30],
    ["MiB", 2 ** 20],
    ["KiB", 2 ** 10],
  ] as const)
    if (bytes >= size) return `${(bytes / size).toFixed(1)} ${unit}`
  return `${Math.round(bytes)} B`
}

export const formatUsage = (resource: Resource, value: number) =>
  resource === "cpu" ? formatCpu(value) : formatBytes(value)

/** used / total as a percentage, or null without a total. */
export const percent = (used: number, total: number | null | undefined) => (total ? (used / total) * 100 : null)

export const formatPercent = (p: number | null) => (p === null ? "—" : `${p < 10 ? p.toFixed(1) : Math.round(p)}%`)
