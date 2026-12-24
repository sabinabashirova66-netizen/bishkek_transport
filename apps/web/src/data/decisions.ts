import { ApiClientError, type ApiClient } from '../api/client'
import type { Alert, Decision, DecisionCreate, DriverCommand, Recommendation, RunEvent, Snapshot } from '../api/types'

export type DecisionsApi = Pick<ApiClient, 'snapshot' | 'recommendations' | 'decide' | 'events'>

export const actionLabels: Record<Recommendation['kind'], string> = {
  NO_ACTION: 'Оставить движение без изменений',
  HOLD: 'Задержать автобус на остановке',
  TRANSFER: 'Перевести автобус на другую линию',
  DISPATCH_RESERVE: 'Выпустить резервный автобус',
  PLAN_FREQUENCY_CHANGE: 'Запланировать изменение частоты',
  SHORT_TURN: 'Выполнить укороченный рейс',
  PLAN_FEEDER: 'Рассмотреть подвозящий маршрут',
}

export const driverCommandLabels: Record<DriverCommand['kind'], string> = {
  HOLD: actionLabels.HOLD,
  TRANSFER: actionLabels.TRANSFER,
  RETURN_TRANSFER: 'Вернуть автобус на исходную линию',
}

export const problemLabels: Record<Alert['kind'], string> = {
  HEADWAY_IRREGULARITY: 'Сбой интервала',
  CAPACITY_RISK: 'Дефицит вместимости',
  DATA_QUALITY: 'Недостаточно данных',
}

export const executionLabels: Record<Decision['execution_status'], string> = {
  not_applicable: 'Исполнение не требуется',
  pending: 'Ожидает исполнения',
  applied: 'Исполнено',
  failed: 'Исполнение не удалось',
}

export const choiceLabels = { accept: 'Принято', reject: 'Отклонено' }

const bishkekTime = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Bishkek',
})
export function decisionTime(value: string) {
  return Number.isFinite(Date.parse(value)) ? bishkekTime.format(new Date(value)) : 'Время не указано'
}

export function recommendationStatus(item: Recommendation, snapshot?: Snapshot): Recommendation['status'] {
  if (item.status !== 'available' || !snapshot) return item.status
  return Date.parse(item.expires_at) <= Date.parse(snapshot.simulation_time) ? 'expired' : 'available'
}

export function linkedEvidence(ids: string[], snapshot: Snapshot) {
  const references = new Set(ids)
  const alerts = snapshot.alerts.filter((alert) => references.has(alert.id))
  for (const alert of alerts) {
    references.delete(alert.id)
    for (const id of alert.evidence_ids) references.add(id)
  }
  const stopId = alerts.length === 1 ? alerts[0].stop_id : undefined
  const measurements = snapshot.measurements.filter((row) =>
    (!stopId || row.stop_id === stopId) && (references.has(row.trip_id) || references.has(row.vehicle_id)))
  const vehicles = snapshot.vehicles.filter((row) => references.has(row.vehicle_id) || (row.trip_id && references.has(row.trip_id)))
  const resolved = new Set([...measurements, ...vehicles].flatMap((row) => [row.trip_id, row.vehicle_id]))
  return { alerts, measurements, vehicles, unresolved: [...references].filter((id) => !resolved.has(id)) }
}

function executionStatus(value: unknown): value is Decision['execution_status'] {
  return typeof value === 'string' && Object.hasOwn(executionLabels, value)
}

// The live API publishes a flat event. Older fixtures include the full decision.
export function decisionHistory(events: RunEvent[], receipts: Decision[]) {
  const decisions = new Map(receipts.map((item) => [item.id, { ...item } as Decision & { acknowledged_at?: string }]))
  for (const { payload, run_id, kind, occurred_at } of [...events].sort((a, b) => a.sequence - b.sequence)) {
    const candidate = payload.decision && typeof payload.decision === 'object'
      ? payload.decision as Record<string, unknown>
      : kind === 'DECISION_RECORDED' ? { ...payload, id: payload.decision_id, run_id, decided_at: occurred_at } : payload
    const { id, recommendation_id, choice, actor, decided_at, execution_status, reason } = candidate
    if (typeof id === 'string' && candidate.run_id === run_id && typeof recommendation_id === 'string'
      && (choice === 'accept' || choice === 'reject') && typeof actor === 'string'
      && typeof decided_at === 'string' && executionStatus(execution_status)) {
      decisions.set(id, { id, run_id, recommendation_id, choice, actor, decided_at, execution_status,
        reason: typeof reason === 'string' ? reason : null })
      continue
    }
    const decisionId = payload.decision_id
    const decision = typeof decisionId === 'string' ? decisions.get(decisionId) : undefined
    if (decision?.run_id !== run_id) continue
    if (executionStatus(payload.execution_status)) {
      decisions.set(decision.id, { ...decision, execution_status: payload.execution_status })
    }
    if (kind === 'DRIVER_COMMAND_ACKNOWLEDGED') {
      decisions.set(decision.id, { ...decision, acknowledged_at: occurred_at })
    }
  }
  return [...decisions.values()].sort((a, b) => Date.parse(b.decided_at) - Date.parse(a.decided_at))
}

export async function readDecisionJournal(api: DecisionsApi, runId: string, after = 0, limit = 100, signal?: AbortSignal) {
  const events: RunEvent[] = []
  for (;;) {
    const page = await api.events(runId, after, limit, signal)
    events.push(...page.items)
    if (page.next_after == null) return events
    if (page.next_after <= after || page.items.length === 0) {
      throw new Error('Сервер вернул неверный курсор журнала')
    }
    after = page.next_after
  }
}

export type DecisionFailure = { message: string; refresh: boolean; kind?: 'expired' }
export function decisionFailure(error: unknown): DecisionFailure {
  if (error instanceof ApiClientError) {
    if (error.status === 410 || /EXPIRED|STALE_RECOMMENDATION/i.test(error.code)) {
      return { message: 'Срок рекомендации истёк. Выберите актуальный вариант после обновления.', refresh: true, kind: 'expired' }
    }
    if (error.status === 409 || error.status === 404 || error.status === 422) {
      return { message: `Сервер не подтвердил решение. ${error.message} Проверьте обновлённые варианты.`, refresh: true }
    }
    if (error.status === 501) {
      return { message: 'Сервер пока не принимает решения диспетчера.', refresh: false }
    }
  }
  return { message: 'Подтверждение сервера не получено. Повторите отправку этого решения.', refresh: false }
}

export function createDecisionSubmitter(api: DecisionsApi) {
  let pending = false
  return (runId: string, item: Recommendation, choice: DecisionCreate['choice'], snapshot?: Snapshot) => {
    if (pending || item.run_id !== runId || recommendationStatus(item, snapshot) !== 'available') return
    const body: DecisionCreate = { recommendation_id: item.id, choice, actor: 'dispatcher' }
    const key = ['b4', runId, body.recommendation_id, body.actor, body.choice].map(encodeURIComponent).join(':')
    pending = true
    return Promise.resolve().then(() => api.decide(runId, body, key)).finally(() => { pending = false })
  }
}
