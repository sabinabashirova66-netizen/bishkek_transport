import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { ApiClient, ApiClientError } from '../api/client'
import type { Confidence, DataValue, Network, Snapshot } from '../api/types'
import { analysisData, fullTripSequences, numeric } from '../data/analysis'

const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium', timeZone: 'Asia/Bishkek' })
const numberFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
const statusLabels = { measured: 'Измерено', estimated: 'Оценено', unavailable: 'Нет данных' }
const qualityLabels: Record<Confidence, string> = { high: 'высокое', medium: 'среднее', low: 'низкое', insufficient_data: 'недостаточно данных' }
const sources: Record<string, string> = { door_counters: 'Счётчики дверей', derived_from_counters: 'Расчёт по счётчикам дверей', GPS: 'GPS' }
const censoredNote = 'места закончились; точное число ожидающих неизвестно'
const format = (value: string) => Number.isFinite(Date.parse(value)) ? dateFormat.format(new Date(value)) : 'Не указано'
const amount = (value: number) => numberFormat.format(value)

function Value({ metric, unit, arrival, max, striped }: { metric: DataValue; unit: string; arrival?: string; max?: number; striped?: boolean }) {
  const value = numeric(metric)
  const status = value === null ? 'unavailable' : metric.status
  const lower = metric.lower
  const upper = metric.upper
  return <div className="analysis-value">
    <details>
      <summary><strong>{value === null ? '—' : `${amount(value)} ${unit}`}</strong> <span>{statusLabels[status]}</span></summary>
      <div className="value-details">
        <div>Источник: {metric.source ? sources[metric.source] ?? metric.source : 'не указан'}</div>
        <div>{metric.observed_at ? `Наблюдение: ${format(metric.observed_at)}` : 'Время наблюдения не указано'}</div>
        {!metric.observed_at && arrival && <div>Прибытие рейса: {format(arrival)}</div>}
        <div>Качество: {qualityLabels[metric.confidence]}</div>
        {value !== null && !metric.censored && (lower != null || upper != null) && <div>Границы: {lower != null ? amount(lower) : '—'} … {upper != null ? amount(upper) : '—'} {unit}</div>}
      </div>
    </details>
    {max !== undefined && <div className={`analysis-track${value === null ? ' missing' : ''}`} aria-hidden="true">
      {value !== null && <span className={striped || status === 'estimated' ? 'striped' : ''} style={{ width: `${Math.max(0, Math.min(100, value / max * 100))}%` }} />}
    </div>}
  </div>
}

function Chart({ title, axis, max, children }: { title: string; axis: string; max?: number; children: ReactNode }) {
  return <section className="analysis-card">
    <h3>{title}</h3>
    <p className="analysis-axis">{axis}</p>
    {max !== undefined && <div className="analysis-scale" aria-hidden="true"><span>0</span><span>{amount(max)}</span></div>}
    {children}
  </section>
}

export function AnalysisCharts({ snapshot, network }: { snapshot: Snapshot; network?: Network }) {
  const data = useMemo(() => analysisData(snapshot, network), [snapshot, network])
  const [selectedStop, setSelectedStop] = useState('')
  const [selectedTrip, setSelectedTrip] = useState('')
  const stopId = data.stops.has(selectedStop) ? selectedStop : data.measurements[0]?.stop_id ?? snapshot.estimates[0]?.stop_id
  const rows = data.measurements.filter((row) => row.stop_id === stopId)
  const tripId = data.measurements.some((row) => row.trip_id === selectedTrip) ? selectedTrip : rows[0]?.trip_id
  const profile = data.measurements.filter((row) => row.trip_id === tripId)
  const estimates = snapshot.estimates.filter((item) => item.stop_id === stopId)
  const sequences = fullTripSequences(rows, data.capacity)
  const boardScale = Math.max(1, ...rows.flatMap((row) => [numeric(row.boardings) ?? 0, numeric(row.alightings) ?? 0]))
  const loadScale = Math.max(1, ...profile.map((row) => Math.max(numeric(row.load_after) ?? 0, data.capacity(row) ?? 0)))
  const timeScale = Math.max(1, ...rows.map((row) => numeric(row.headway_minutes) ?? 0))

  return <>
    <div className="analysis-meta">
      <span>Снимок на <strong>{format(snapshot.simulation_time)}</strong> · Бишкек</span>
      <span>Качество данных: <strong>{qualityLabels[snapshot.data_quality]}</strong></span>
    </div>
    <p className="analysis-guide"><strong>Измерено</strong> — по наблюдениям. <strong>Оценено</strong> — расчёт с неопределённостью. <strong>Нет данных</strong> — значение отсутствует; ноль показан отдельно. Нажмите на значение, чтобы увидеть источник и время.</p>
    {snapshot.measurements.length === 0 && snapshot.estimates.length === 0 ? <p role="status">В снимке пока нет измерений или оценок.</p> : <>
      <div className="analysis-stop">
        <label>Остановка <select value={stopId ?? ''} onChange={(event) => { setSelectedStop(event.target.value); setSelectedTrip('') }}>
          {[...data.stops].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        <span aria-live="polite">{profile.length ? `Профиль · ${tripId}` : 'Профиль рейса недоступен'}</span>
      </div>
      <div className="analysis-full">
        <h3>Последовательные заполненные рейсы</h3>
        {sequences.length ? <ul>{sequences.map((sequence) => <li key={sequence[0].trip_id}>
          <strong>{sequence.length} подряд</strong> · {sequence.map((row) => row.trip_id).join(' → ')}
        </li>)}</ul> : <p>{rows.length ? 'Среди наблюдаемых прибытий серии не подтверждены.' : 'На остановке пока нет наблюдений.'}</p>}
        <small>На выбранной остановке учитываем измеренную загрузку на уровне вместимости и посадки с отметкой об ограничении мест.</small>
      </div>
      <div className="analysis-grid">
        <Chart title="Входы и выходы" axis="Прибытия рейсов · пассажиры" max={rows.length ? boardScale : undefined}>
          {!rows.length && <p>Нет данных о посадке и высадке.</p>}
          {rows.map((row) => <article className="analysis-row" key={`${row.trip_id}/${row.arrival_at}`}>
            <button type="button" className="analysis-point" aria-pressed={tripId === row.trip_id} onClick={() => setSelectedTrip(row.trip_id)}>{format(row.arrival_at)} · {row.trip_id}</button>
            <div className="analysis-series"><span>Вошли</span><Value metric={row.boardings} unit="пасс." arrival={row.arrival_at} max={boardScale} /></div>
            <div className="analysis-series"><span>Вышли</span><Value metric={row.alightings} unit="пасс." arrival={row.arrival_at} max={boardScale} striped /></div>
            {row.boardings.censored && <p className="analysis-censored">{censoredNote}</p>}
          </article>)}
        </Chart>
        <Chart title="Загрузка по участкам" axis="Участки рейса · пассажиры в салоне после остановки" max={profile.length ? loadScale : undefined}>
          {!profile.length && <p>Нет данных о загрузке рейса.</p>}
          {profile.map((row) => {
            const next = data.nextStop(row.stop_id)
            const capacity = data.capacity(row)
            return <article className="analysis-row" key={`${row.stop_id}/${row.arrival_at}`}>
              <button className="analysis-point" type="button" aria-pressed={stopId === row.stop_id} onClick={() => setSelectedStop(row.stop_id)}>
                {next ? `${data.stopName(row.stop_id)} → ${data.stopName(next)}` : `После остановки «${data.stopName(row.stop_id)}»`}
              </button>
              <Value metric={row.load_after} unit="пасс." arrival={row.arrival_at} max={loadScale} />
              {capacity !== undefined && <small>Вместимость · {amount(capacity)} пасс.</small>}
            </article>
          })}
        </Chart>
        <Chart title="Интервалы во времени" axis="Время прибытия · минуты с предыдущего рейса" max={rows.length ? timeScale : undefined}>
          {!rows.length && <p>Нет данных об интервалах.</p>}
          {rows.map((row) => <article className="analysis-row" key={`${row.trip_id}/${row.arrival_at}`}>
            <button className="analysis-point" type="button" aria-pressed={tripId === row.trip_id} onClick={() => setSelectedTrip(row.trip_id)}>{format(row.arrival_at)} · {row.trip_id}</button>
            <Value metric={row.headway_minutes} unit="мин" arrival={row.arrival_at} max={timeScale} />
          </article>)}
        </Chart>
        <Chart title="Оценка спроса" axis="Окна наблюдений · пассажиры в час">
          {!estimates.length && <p>Нет оценки для этой остановки.</p>}
          {estimates.map((item) => <article className="analysis-row" key={`${item.direction_id}/${item.window_start}/${item.window_end}`}>
            <strong>{format(item.window_start)} — {format(item.window_end)}</strong>
            <Value metric={item.passengers_per_hour} unit="пасс./ч" />
            <p>{item.basis} · наблюдений {item.sample_count}</p>
          </article>)}
        </Chart>
      </div>
    </>}
  </>
}

type SnapshotState = { kind: 'loading' | 'empty' | 'offline' } | { kind: 'error'; message: string } | { kind: 'ready'; snapshot: Snapshot; receivedAt: string }

export function Analysis({ network, demo, online }: { network?: Network; demo: boolean; online: boolean }) {
  const client = useMemo(() => new ApiClient(import.meta.env.VITE_API_URL || '/api/v1'), [])
  const [runId, setRunId] = useState(() => new URLSearchParams(window.location.search).get('run_id')?.trim() ?? '')
  const [draft, setDraft] = useState(runId)
  const [revision, setRevision] = useState(0)
  const [response, setResponse] = useState<{ runId: string; revision: number; state: SnapshotState }>()
  const refresh = () => setRevision((current) => current + 1)
  const demoNetwork = !runId && demo ? network : undefined

  useEffect(() => {
    if (!online) return
    const controller = new AbortController()
    const save = (state: SnapshotState) => {
      if (!controller.signal.aborted) setResponse({ runId, revision, state })
    }
    const saveSnapshot = (snapshot: Snapshot) => save({ kind: 'ready', snapshot, receivedAt: new Date().toISOString() })
    if (runId) client.snapshot(runId, controller.signal).then(saveSnapshot).catch((error: unknown) => {
      if (error instanceof ApiClientError && error.status === 0) save({ kind: 'offline' })
      else if (error instanceof ApiClientError && error.status === 501) save({ kind: 'error', message: 'Сервер пока не предоставляет снимки прогонов.' })
      else if (error instanceof ApiClientError && error.status === 404) save({ kind: 'error', message: 'Прогон не найден. Проверьте идентификатор.' })
      else save({ kind: 'error', message: 'Не удалось получить снимок прогона.' })
    })
    else if (import.meta.env.DEV && demoNetwork) import('../data/analysis-fixture')
      .then(({ fixtureSnapshot }) => saveSnapshot(fixtureSnapshot(demoNetwork)))
      .catch(() => save({ kind: 'error', message: 'Не удалось загрузить учебный снимок.' }))
    return () => controller.abort()
  }, [client, demoNetwork, online, revision, runId])

  const state: SnapshotState = !online ? { kind: 'offline' }
    : response?.runId === runId && response.revision === revision ? response.state
    : runId || demoNetwork ? { kind: 'loading' } : { kind: 'empty' }
  const shown = state.kind === 'ready' ? state
    : state.kind === 'loading' && response?.runId === runId && response.state.kind === 'ready' ? response.state : undefined

  function selectRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const id = draft.trim()
    if (!id) return
    setRunId(id)
    const url = new URL(window.location.href)
    url.searchParams.set('run_id', id)
    window.history.replaceState(null, '', url)
    refresh()
  }

  return <section className="analysis-workspace" aria-labelledby="analysis-title">
    <header className="analysis-header">
      <div><h2 id="analysis-title">Анализ</h2><p>{!runId && demo ? 'Учебный снимок · данные для разработки' : 'Источник · серверный снимок прогона'}</p></div>
      <form onSubmit={selectRun}>
        <label>Идентификатор прогона <input value={draft} onChange={(event) => setDraft(event.target.value)} required /></label>
        <button type="submit" className="button primary" disabled={!online || !draft.trim()}>Открыть</button>
      </form>
    </header>
    {shown && <>
      <div className="analysis-current"><span>Прогон · {shown.snapshot.run_id}</span><button className="button secondary" type="button" onClick={refresh} disabled={state.kind === 'loading'}>Обновить снимок</button></div>
      <p className="analysis-axis">Получен {format(shown.receivedAt)} · Бишкек</p>
      <AnalysisCharts key={shown.snapshot.run_id} snapshot={shown.snapshot} network={runId && demo ? undefined : network} />
    </>}
    {state.kind !== 'ready' && <div className="analysis-status" role={state.kind === 'error' || state.kind === 'offline' ? 'alert' : 'status'}>
      {state.kind === 'empty' && <p>Нет данных. Укажите идентификатор прогона, чтобы загрузить измерения.</p>}
      {state.kind === 'loading' && <p>Загружаем снимок прогона…</p>}
      {state.kind === 'offline' && <p>Соединение потеряно. Повторите запрос после восстановления связи.</p>}
      {state.kind === 'error' && <p>{state.message}</p>}
      {(state.kind === 'error' || state.kind === 'offline') && <button className="button secondary" type="button" disabled={!online} onClick={refresh}>Повторить</button>}
    </div>}
  </section>
}
