import { ApiClientError } from '../api/client'
import type { Alert, DataValue, Decision, Network, Recommendation, RunEvent } from '../api/types'
import { fixtureSnapshot } from './analysis-fixture'
import type { DecisionsApi } from './decisions'

export const fixtureRunId = 'b4-demo-decisions'

export function fixtureDecisions(network: Network): DecisionsApi {
  const snapshot = { ...fixtureSnapshot(network), run_id: fixtureRunId }
  const intervalRows = snapshot.measurements.filter((row) => row.headway_minutes.value === 14)
  const fullRows = snapshot.measurements.filter((row) => row.boardings.censored)
  const alerts: Alert[] = [
    { id: 'b4-interval', kind: 'HEADWAY_IRREGULARITY', severity: 'warning',
      message: 'На контрольной остановке измерен интервал 14 минут.', evidence_ids: intervalRows.map((row) => row.trip_id) },
    { id: 'b4-capacity', kind: 'CAPACITY_RISK', severity: 'critical',
      message: 'Два последовательных рейса ушли заполненными с одной остановки.', evidence_ids: fullRows.map((row) => row.trip_id) },
  ]
  snapshot.alerts = alerts
  const estimate = (value: number, unit: string, lower: number, upper: number): DataValue => ({
    value, unit, lower, upper, status: 'estimated', confidence: 'medium',
    source: 'Учебный расчёт для B4', observed_at: snapshot.simulation_time,
  })
  const sample = (id: string, kind: Recommendation['kind'], alert: Alert, reason: string): Recommendation => ({
    id, run_id: fixtureRunId, kind, status: 'available', reason, evidence_ids: [alert.id],
    constraints: [], calculation_version: 'b4-fixture-v1', expires_at: '2026-12-05T01:50:00Z',
  })
  const items: Recommendation[] = [
    { ...sample('b4-hold', 'HOLD', alerts[0], 'Короткая выдержка следующего автобуса выровняет интервалы между соседними рейсами.'),
      forecast: { headway_minutes: estimate(9, 'minutes', 8, 10), in_vehicle_delay_minutes: estimate(1, 'minutes', 1, 2) },
      constraints: ['Выдержка до двух минут на разрешённой остановке.'] },
    { ...sample('b4-reserve', 'DISPATCH_RESERVE', alerts[1], 'Дополнительный выпуск дал бы места на перегруженном участке.'),
      status: 'unavailable', unavailable_reason: 'Нет готовой резервной машины.', constraints: ['Для выпуска нужен свободный автобус с водителем.'] },
    { ...sample('b4-short-turn', 'SHORT_TURN', alerts[1], 'Укороченный рейс может добавить мест на загруженном участке.'),
      status: 'unavailable', unavailable_reason: 'Точка разворота не подтверждена, обслуживание дальних остановок не обеспечено.',
      constraints: ['Нужны разрешённый разворот и подтверждённое обслуживание дальних остановок.'] },
    { ...sample('b4-frequency', 'PLAN_FREQUENCY_CHANGE', alerts[1], 'Пересмотреть выпуск для утреннего периода.'),
      constraints: ['Требуются дополнительные машины и проверка спроса в сопоставимых прогонах.'] },
  ]
  const events: RunEvent[] = []
  const receipts = new Map<string, Decision>()
  return {
    async snapshot() { return snapshot },
    async recommendations() { return { items: items.map((item) => ({ ...item })) } },
    async events(_runId, after = 0, limit = 100) {
      const rest = events.filter((event) => event.sequence > after)
      const page = rest.slice(0, limit)
      return { items: page, next_after: rest.length > limit ? page.at(-1)?.sequence : null }
    },
    async decide(runId, body, key) {
      const saved = receipts.get(key)
      if (saved) return saved
      const item = items.find((entry) => entry.id === body.recommendation_id && entry.run_id === runId)
      if (!item) throw new ApiClientError('Рекомендация не найдена.', 404, 'RECOMMENDATION_NOT_FOUND')
      if (item.status !== 'available') throw new ApiClientError('Выбранный вариант недоступен.', 409, 'RECOMMENDATION_UNAVAILABLE')
      const decision: Decision = { ...body, id: `b4-demo-decision-${events.length + 1}`, run_id: runId,
        decided_at: snapshot.simulation_time,
        execution_status: body.choice === 'accept' && item.kind === 'HOLD' ? 'pending' : 'not_applicable' }
      item.status = 'decided'
      receipts.set(key, decision)
      events.push({ sequence: events.length + 1, run_id: runId, occurred_at: decision.decided_at,
        kind: 'decision', payload: { decision } })
      return decision
    },
  }
}
