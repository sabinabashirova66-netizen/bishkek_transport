import { useState, type FormEvent } from 'react'
import { ApiClient, ApiClientError } from '../api/client'
import type { Comparison as Result, Policy, Run, RunMetrics } from '../api/types'

export const policies: Policy[] = ['FIXED', 'HEADWAY', 'CAPACITY_AWARE']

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
  if (rest.some((run) => run.seed !== first.seed)) return 'Значения seed различаются.'
  if (runs.some((run) => !run.manifest_hash)) return 'Сервер не вернул manifest внешних событий для каждого прогона.'
  if (rest.some((run) => run.manifest_hash !== first.manifest_hash)) return 'Manifest внешних событий различается.'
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

  return <section className="analysis-workspace comparison-workspace" aria-labelledby="comparison-title">
    <h2 id="comparison-title">Сравнение завершённых прогонов</h2>
    <form className="run-fields" onSubmit={compare}>
      {options.map((entries, index) => <label key={policies[index]}>{policies[index]}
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
      <p>Сценарий {result.scenario_id} · seed {result.seed} · manifest <code>{result.manifest_hash}</code></p>
      {result.warning && <p role="status">{result.warning}</p>}
      {result.comparable ? <div className="comparison-table"><table>
        <caption>Итоговые показатели сервера</caption>
        <thead><tr><th scope="col">Показатель</th>{policies.map((policy) => <th key={policy} scope="col">{policy}</th>)}</tr></thead>
        <tbody>{metrics.map(([field, label]) => <tr key={field}><th scope="row">{label}</th>
          {ids.map((id) => {
            const value = result.runs.find((run) => run.run_id === id)?.[field]
            return <td key={id}>{typeof value !== 'number' ? '—' : format.format(field === 'missed_first_boarding_ratio' ? value * 100 : value)}</td>
          })}
        </tr>)}</tbody>
      </table></div> : !result.warning && <p role="status">Сервер отклонил сопоставимость выбранных прогонов.</p>}
      <p>В контракте API 1.0.0 отсутствует маршрут экспорта.</p>
    </>}
  </section>
}
