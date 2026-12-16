import type { Confidence, DataValue, Observation } from '../api/types'

export const qualityLabels: Record<Confidence, string> = {
  high: 'высокое', medium: 'среднее', low: 'низкое', insufficient_data: 'недостаточно данных',
}

const sources: Record<string, string> = {
  door_counters: 'Счётчики дверей',
  derived_from_counters: 'Расчёт по счётчикам дверей',
  fare: 'Карточные события · данные симуляции',
  none: 'Источник недоступен',
  GPS: 'GPS',
}

export function sourceLabel(source?: string | null) {
  return source ? sources[source] ?? source : 'Не указан'
}

const coverageLabels = { complete: 'Полный охват', partial: 'Неполный охват', unavailable: 'Нет наблюдений' }
const agreementLabels = { consistent: 'Учёт согласован', conflict: 'Показания расходятся', not_checked: null }

export function observationSummary(observation: Observation, reading: DataValue) {
  return [
    sourceLabel(observation.primary_source),
    coverageLabels[observation.coverage],
    `Качество: ${qualityLabels[reading.confidence]}`,
    agreementLabels[observation.agreement],
    observation.reason,
  ].filter(Boolean).join(' · ')
}

export function fareSummary(observation?: Observation | null) {
  if (observation?.fare_entries == null || observation.fare_exits == null) return null
  return `${sources.fare}: входы ${observation.fare_entries} · выходы ${observation.fare_exits}`
}
