import { useState, type FormEvent } from 'react'
import { ApiClient, ApiClientError } from '../api/client'
import type { Comparison as Result, Policy, Run, RunMetrics } from '../api/types'

export const policies: Policy[] = ['FIXED', 'HEADWAY', 'CAPACITY_AWARE']
export const policyLabels: Record<Policy, string> = {
  FIXED: 'Фиксированное расписание',
  HEADWAY: 'Управление интервалом',
  CAPACITY_AWARE: 'С учётом вместимости',
}

const metrics: Array<[keyof Omit<RunMetrics, 'run_id' | 'completed_at'>, string]> = [
  ['mean_wait_minutes', 'Среднее ожидание, мин'],
  ['p90_wait_minutes', 'P90 ожидания, мин'],
  ['missed_first_boarding_ratio', 'Не сели в первый автобус, %'],
  ['passenger_wait_minutes', 'Ожидание, пассажиро-мин'],
  ['overloaded_trip_count', 'Переполненные рейсы'],
  ['mean_headway_minutes', 'Средний интервал, мин'],
  ['p95_headway_minutes', 'P95 интервала, мин'],
  ['bus_hours', 'Затраты, автобусо-ч'],
  ['decision_rejection_count', 'Отклонённые решения'],
]
const format = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })

function mismatch(runs: Run[]) {
  const [first, ...rest] = runs
  if (rest.some((run) => run.scenario_id !== first.scenario_id)) return 'Сценарии различаются.'
  if (rest.some((run) => run.seed !== first.seed)) return 'Начальные числа генератора (seed) различаются.'
  if (runs.some((run) => !run.manifest_hash)) return 'Для проверки нужен хеш внешних событий каждого прогона.'
  if (rest.some((run) => run.manifest_hash !== first.manifest_hash)) return 'Хеши внешних событий различаются.'
}

export function Comparison({ api, runs, online }: { api: ApiClient; runs: Run[]; online: boolean }) {
  const [selected, setSelected] = useState<Partial<Record<Policy, string>>>({})
  const [response, setResponse] = useState<{ key: string; result?: Result; error?: string }>()
  const [busy, setBusy] = useState(false)
  const completed = runs.filter((run) => run.status === 'completed')
  const options = policies.map((policy) => completed.filter((run) => run.policy === policy))
  const ids = options.map((entries, index) => selected[policies[index]] ?? entries[0]?.id ?? '')
  const chosen = ids.map((id) => completed.find((run) => run.id === id)).filter((run) => run !== undefined)
  const warning = chosen.length === policies.length ? mismatch(chosen) : undefined
  const key = JSON.stringify(ids)
  const current = response?.key === key ? response : undefined
  const result = current?.result

  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !online || warning || chosen.length !== policies.length) return
    setBusy(true)
    setResponse(undefined)
    try {
      setResponse({ key, result: await api.compare({ run_ids: ids }) })
    } catch (error) {
      setResponse({ key, error: error instanceof ApiClientError ? error.message : 'Не удалось получить сравнение.' })
    } finally {
      setBusy(false)
    }
  }

  function download() {
    if (!result) return
    const url = URL.createObjectURL(new Blob([JSON.stringify(result)], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `comparison-${result.id}.json`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <section className="analysis-workspace comparison-workspace" aria-labelledby="comparison-title">
    <h2 id="comparison-title">Сравнение завершённых прогонов</h2>
    <form className="run-fields" onSubmit={compare}>
      {options.map((entries, index) => <label key={policies[index]}>{policyLabels[policies[index]]}
        <select value={ids[index]} disabled={busy || !entries.length} onChange={(event) => setSelected({ ...selected, [policies[index]]: event.target.value })}>
          {!entries.length && <option value="">Нет завершённых прогонов</option>}
          {entries.map((run) => <option key={run.id} value={run.id}>{run.scenario_id} · seed {run.seed} · {run.id}</option>)}
        </select>
      </label>)}
      <button className="button primary" disabled={!online || busy || Boolean(warning) || chosen.length !== policies.length}>Сравнить</button>
    </form>
    {chosen.length < policies.length && <p>Завершите по одному прогону каждой политики.</p>}
    {warning && <p role="status">{warning}</p>}
    {busy && <p role="status">Получаем показатели с сервера…</p>}
    {current?.error && <p role="alert">{current.error}</p>}
    {result && <>
      <p>Сценарий {result.scenario_id} · seed {result.seed} · хеш внешних событий <code>{result.manifest_hash}</code></p>
      {result.warning && <p role="status">{result.warning}</p>}
      {result.comparable ? <div className="comparison-table" role="region" aria-labelledby="comparison-caption" tabIndex={0}><table>
        <caption id="comparison-caption">Итоговые показатели сервера</caption>
        <thead><tr><th scope="col">Показатель</th>{policies.map((policy) => <th key={policy} scope="col">{policyLabels[policy]}</th>)}</tr></thead>
        <tbody>{metrics.map(([field, label]) => <tr key={field}><th scope="row">{label}</th>
          {ids.map((id) => {
            const value = result.runs.find((run) => run.run_id === id)?.[field]
            return <td key={id}>{typeof value !== 'number' ? '—' : format.format(field === 'missed_first_boarding_ratio' ? value * 100 : value)}</td>
          })}
        </tr>)}</tbody>
      </table></div> : !result.warning && <p role="status">Сервер отклонил сопоставимость выбранных прогонов.</p>}
      <button className="button secondary" type="button" onClick={download}>Скачать сравнение JSON</button>
    </>}
  </section>
}
