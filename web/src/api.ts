// Typy i wywołania API serwera (src/etl_studio/server.py).

export type Category = 'source' | 'transform' | 'target' | 'task'
export type FlowKind = 'data' | 'control'

export interface ComponentInfo {
  type: string
  category: Category
  title: string
  description: string
  inputs: string[]
  optionalInputs?: string[]
  outputs: string[]
  configSchema: Record<string, unknown>
}

export interface FlowNode {
  id: string
  type: string
  config: Record<string, unknown>
  position?: { x: number; y: number }
}

export interface FlowEdge {
  from: string
  to: string
  condition?: string
}

export interface Flow {
  id: string
  name?: string
  kind?: FlowKind
  parameters?: Record<string, unknown>
  nodes: FlowNode[]
  edges: FlowEdge[]
}

export interface FlowSummary {
  id: string
  name?: string
  kind: FlowKind
}

export interface FlowOverview {
  id: string
  name?: string | null
  kind: FlowKind
  nodes: number
  modified: string
  schedule: (Schedule & { description: string }) | null
  last_run: RunRecord | null
}

export interface Problem {
  node: string | null
  message: string
}

export interface NodeStats {
  node: string
  type: string
  status: 'pending' | 'ok' | 'failed' | 'skipped'
  seconds: number
  rows_out: Record<string, number>
  error: string | null
  message?: string | null
}

export interface ColumnProfile {
  name: string
  nulls: number
  distinct: number | null
  min: string | null
  max: string | null
}

export interface Preview {
  columns: { name: string; type: string }[]
  rows: Record<string, unknown>[]
  total: number
  profile?: ColumnProfile[]
}

export interface RunResponse {
  ok: boolean
  problems: Problem[]
  nodes: NodeStats[]
  previews: Record<string, Preview>
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
    } catch {
      /* odpowiedź bez JSON */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  return res.json() as Promise<T>
}

export interface RunRecord {
  id: number
  flow_id: string
  trigger: 'manual' | 'schedule'
  status: 'queued' | 'running' | 'ok' | 'failed'
  created_at: string
  started_at: string | null
  finished_at: string | null
  error: string | null
  nodes: NodeStats[]
  has_log?: boolean
  log?: string | null
}

export interface Schedule {
  flow_id: string
  cron: string
  timezone: string
  enabled: boolean
  next_run_at: string | null
  last_run_at: string | null
}

export type ConnectionData = Record<string, unknown> & { kind: 'sql' | 'http' | 'smtp' }

export interface NotificationSettings {
  enabled: boolean
  smtp_connection: string | null
  recipients: string[]
  on_failure: boolean
  on_success: boolean
  only_scheduled: boolean
  app_url: string | null
}

export const api = {
  enqueueRun: (flowId: string) => call<RunRecord>('POST', `/api/flows/${encodeURIComponent(flowId)}/runs`),
  runs: (flowId: string) => call<RunRecord[]>('GET', `/api/runs?flow_id=${encodeURIComponent(flowId)}&limit=30`),
  schedule: (flowId: string) => call<Schedule | null>('GET', `/api/flows/${encodeURIComponent(flowId)}/schedule`),
  saveSchedule: (flowId: string, body: { cron: string; timezone: string; enabled: boolean }) =>
    call<Schedule>('PUT', `/api/flows/${encodeURIComponent(flowId)}/schedule`, body),
  deleteSchedule: (flowId: string) => call<{ ok: boolean }>('DELETE', `/api/flows/${encodeURIComponent(flowId)}/schedule`),
  connectionTypes: () => call<Record<string, Record<string, unknown>>>('GET', '/api/connection-types'),
  connections: () => call<Record<string, ConnectionData>>('GET', '/api/connections'),
  secrets: () => call<{ backend: 'vault' | 'file'; description: string }>('GET', '/api/secrets'),
  saveConnection: (name: string, data: ConnectionData) =>
    call<ConnectionData>('PUT', `/api/connections/${encodeURIComponent(name)}`, data),
  deleteConnection: (name: string) => call<{ ok: boolean }>('DELETE', `/api/connections/${encodeURIComponent(name)}`),
  testConnection: (name: string) =>
    call<{ ok: boolean; message: string }>('POST', `/api/connections/${encodeURIComponent(name)}/test`),
  notifications: () => call<NotificationSettings>('GET', '/api/notifications'),
  saveNotifications: (s: NotificationSettings) => call<NotificationSettings>('PUT', '/api/notifications', s),
  testNotifications: (s: NotificationSettings) =>
    call<{ ok: boolean; message: string }>('POST', '/api/notifications/test', s),
  getRun: (id: number) => call<RunRecord>('GET', `/api/runs/${id}`),
  flowState: (flowId: string) =>
    call<{ name: string; value: unknown; updated_at: string }[]>('GET', `/api/flows/${encodeURIComponent(flowId)}/state`),
  deleteFlowState: (flowId: string, name: string) =>
    call<{ deleted: number }>('DELETE', `/api/flows/${encodeURIComponent(flowId)}/state/${encodeURIComponent(name)}`),
  overview: () => call<FlowOverview[]>('GET', '/api/overview'),
  components: () => call<ComponentInfo[]>('GET', '/api/components'),
  listFlows: () => call<FlowSummary[]>('GET', '/api/flows'),
  getFlow: (id: string) => call<Flow>('GET', `/api/flows/${encodeURIComponent(id)}`),
  saveFlow: (flow: Flow) => call<Flow>('PUT', `/api/flows/${encodeURIComponent(flow.id)}`, flow),
  validate: (flow: Flow) => call<{ problems: Problem[] }>('POST', '/api/validate', flow),
  run: (flow: Flow, dryRun = false) => call<RunResponse>('POST', `/api/run${dryRun ? '?dry_run=true' : ''}`, flow),
}
