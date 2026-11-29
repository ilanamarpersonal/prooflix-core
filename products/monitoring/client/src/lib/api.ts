import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { request } from "@prooflix/ui/app/request"

import type { Channel, Limit, LimitIn, MonitoringAlert, MonitorStatus, Point, Range, Usage } from "./types"

// shared by every product: the API error and sign-in state
export { ApiError } from "@prooflix/ui/lib/api-error"
export { useAuthStatus } from "@prooflix/ui/auth/api"

const json = (body: unknown) => JSON.stringify(body)

export const api = {
  status: () => request<MonitorStatus>("/monitoring/status"),
  poll: () => request<MonitorStatus>("/monitoring/poll", { method: "POST" }),
  usage: (range: Range) => request<Usage>(`/monitoring/usage?range=${range}`),
  history: (key: string, range: Range) =>
    request<{ key: string; points: Point[] }>(`/monitoring/history?key=${encodeURIComponent(key)}&range=${range}`),
  limits: () => request<Limit[]>("/monitoring/limits"),
  createLimit: (body: LimitIn) => request<Limit>("/monitoring/limits", { method: "POST", body: json(body) }),
  updateLimit: (id: string, body: LimitIn) =>
    request<Limit>(`/monitoring/limits/${encodeURIComponent(id)}`, { method: "PUT", body: json(body) }),
  deleteLimit: (id: string) => request<void>(`/monitoring/limits/${encodeURIComponent(id)}`, { method: "DELETE" }),
  channels: () => request<Channel[]>("/monitoring/channels"),
  alerts: () => request<MonitoringAlert[]>("/monitoring/alerts"),
  dismissAlerts: (ids: string[] | null) =>
    request<{ dismissed: number }>("/monitoring/alerts/dismiss", { method: "POST", body: json({ ids }) }),
}

/** Usage refreshes on the server's poll interval (30 s), a little after each poll. */
export const useUsage = (range: Range) =>
  useQuery({
    queryKey: ["monitoring", "usage", range],
    queryFn: () => api.usage(range),
    placeholderData: (previous) => previous,
    refetchInterval: (q) => ((q.state.data?.interval_seconds ?? 30) * 1000) / 2,
  })

export const usePodHistory = (key: string | null, range: Range) =>
  useQuery({
    queryKey: ["monitoring", "history", key, range],
    queryFn: () => api.history(key!, range),
    enabled: !!key,
    refetchInterval: 15_000,
  })

export const useLimits = () =>
  useQuery({ queryKey: ["monitoring", "limits"], queryFn: api.limits, refetchInterval: 15_000 })
export const useChannels = () => useQuery({ queryKey: ["monitoring", "channels"], queryFn: api.channels })
export const useMonitoringAlerts = () =>
  useQuery({ queryKey: ["monitoring", "alerts"], queryFn: api.alerts, refetchInterval: 15_000 })

/** A change to the limits or a poll: everything the monitoring screens show is read again. */
export function useMonitoringMutation<A, R>(fn: (a: A) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: ["monitoring"] }) })
}
