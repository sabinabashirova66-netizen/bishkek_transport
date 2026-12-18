import type { AdvanceRequest, Comparison, ComparisonCreate, ControlRequest, Decision, DecisionCreate, DriverCommand, DriverCommandCreate, DriverView, EventPage, ExperimentCreate, ExperimentGroup, Health, Network, RecommendationList, Run, RunCreate, RunFilters, RunMetrics, RunPage, ScenarioCatalog, Snapshot, WorkspaceIdentity } from './types'

export class ApiClientError extends Error {
  constructor(message: string, public readonly status: number, public readonly code = 'HTTP_ERROR', public readonly details?: Record<string, unknown> | null) { super(message) }
}
export class ApiClient {
  constructor(private readonly baseUrl = '/api/v1', private readonly fetcher: typeof fetch = globalThis.fetch.bind(globalThis)) {}
  private async response(path: string, init?: RequestInit): Promise<Response> {
    let response: Response
    const headers = new Headers(init?.headers)
    headers.set('Accept', 'application/json')
    try { response = await this.fetcher(`${this.baseUrl}${path}`, { ...init, headers }) }
    catch { throw new ApiClientError('Не удалось соединиться с сервером', 0, 'NETWORK_ERROR') }
    if (!response.ok) {
      const body = await response.json().catch(() => null) as { code?: string; message?: string; details?: Record<string, unknown> | null } | null
      throw new ApiClientError(body?.message ?? `Сервер вернул ошибку ${response.status}`, response.status, body?.code, body?.details)
    }
    return response
  }
  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    return (await this.response(path, init)).json() as Promise<T>
  }
  private json(method: string, body: unknown, extraHeaders?: HeadersInit): RequestInit {
    const headers = new Headers(extraHeaders)
    headers.set('Content-Type', 'application/json')
    return { method, headers, body: JSON.stringify(body) }
  }
  session = () => this.request<WorkspaceIdentity>('/session')
  login = (username: string, password: string) =>
    this.request<WorkspaceIdentity>('/session', this.json('POST', { username, password }))
  logout = () => this.response('/session', { method: 'DELETE' })
  driverSnapshot = (signal?: AbortSignal) => this.request<DriverView>('/driver/snapshot', { signal })
  assignDriver = (vehicleId: string, runId: string) =>
    this.response(`/driver-assignments/${encodeURIComponent(vehicleId)}`, this.json('PUT', { run_id: runId }))
  health = () => this.request<Health>('/health')
  network = () => this.request<Network>('/network')
  scenarios = () => this.request<ScenarioCatalog>('/scenarios')
  listRuns = (filters: RunFilters, limit: number, after?: string, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: String(limit) })
    for (const [key, value] of Object.entries(filters)) {
      if (value) query.set(key, value)
    }
    if (after) query.set('after', after)
    return this.request<RunPage>(`/runs?${query}`, { signal })
  }
  createRun = (body: RunCreate) => this.request<Run>('/runs', this.json('POST', body))
  run = (runId: string, signal?: AbortSignal) => this.request<Run>(`/runs/${encodeURIComponent(runId)}`, { signal })
  advance = (runId: string, body: AdvanceRequest) => this.request<Snapshot>(`/runs/${encodeURIComponent(runId)}/advance`, this.json('POST', body))
  control = (runId: string, body: ControlRequest) => this.request<Run>(`/runs/${encodeURIComponent(runId)}/control`, this.json('POST', body))
  snapshot = (runId: string, signal?: AbortSignal) => this.request<Snapshot>(`/runs/${encodeURIComponent(runId)}/snapshot`, { signal })
  recommendations = (runId: string) => this.request<RecommendationList>(`/runs/${encodeURIComponent(runId)}/recommendations`)
  decide = (runId: string, body: DecisionCreate, idempotencyKey: string) => this.request<Decision>(`/runs/${encodeURIComponent(runId)}/decisions`, this.json('POST', body, { 'Idempotency-Key': idempotencyKey }))
  sendCommand = (runId: string, body: DriverCommandCreate) =>
    this.request<Decision>(`/runs/${encodeURIComponent(runId)}/driver-commands`, this.json('POST', body))
  acknowledgeCommand = (runId: string, id: string, vehicleId: string) =>
    this.request<DriverCommand>(`/runs/${encodeURIComponent(runId)}/driver-commands/${encodeURIComponent(id)}/receipt/${encodeURIComponent(vehicleId)}`, { method: 'PUT' })
  events = (runId: string, after = 0, limit = 100, signal?: AbortSignal) => this.request<EventPage>(`/runs/${encodeURIComponent(runId)}/events?after=${after}&limit=${limit}`, { signal })
  metrics = (runId: string) => this.request<RunMetrics>(`/runs/${encodeURIComponent(runId)}/metrics`)
  compare = (body: ComparisonCreate) => this.request<Comparison>('/comparisons', this.json('POST', body))
  createExperiment = (body: ExperimentCreate, key: string) => this.request<ExperimentGroup>('/experiment-groups', this.json('POST', body, { 'Idempotency-Key': key }))
  experiment = (id: string, signal?: AbortSignal) => this.request<ExperimentGroup>(`/experiment-groups/${encodeURIComponent(id)}`, { signal })
  exportExperiment = async (id: string) =>
    (await this.response(`/experiment-groups/${encodeURIComponent(id)}/export`)).blob()
  resumeExperiment = (id: string) => this.request<ExperimentGroup>(`/experiment-groups/${encodeURIComponent(id)}/resume`, { method: 'POST' })
  streamUrl = (runId: string) => `${this.baseUrl}/runs/${encodeURIComponent(runId)}/stream`
}
