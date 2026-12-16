import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { DataValue, Network, Snapshot, StopMeasurement } from '../api/types'
import { fareSummary, observationSummary, qualityLabels, sourceLabel } from '../data/observations'
import { analysisData, fullTripSequences, numeric } from '../data/analysis'

const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium', timeZone: 'Asia/Bishkek' })
const numberFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
const statusLabels = { measured: 'Измерено', estimated: 'Оценено', unavailable: 'Нет данных' }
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
      <summary><strong>{value === null ? statusLabels.unavailable : `${amount(value)} ${unit}`}</strong>{value !== null && <> <span>{statusLabels[status]}</span></>}</summary>
      <div className="value-details">
        <div>Источник: {sourceLabel(metric.source)}</div>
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

function ObservationNote({ row }: { row: StopMeasurement }) {
  const observation = row.observation
  if (!observation) return null
  const fare = fareSummary(observation)
  return <div className="observation-note">
    <small>{observationSummary(observation, row.load_after)}</small>
    {fare && <small>{fare}</small>}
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
            <ObservationNote row={row} />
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
              <ObservationNote row={row} />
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

export function DemoAnalysis({ network }: { network?: Network }) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!import.meta.env.DEV || !network) return
    let active = true
    import('../data/analysis-fixture').then(({ fixtureSnapshot }) => {
      if (active) setSnapshot(fixtureSnapshot(network))
    }).catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [network])

  return <section className="analysis-workspace" aria-labelledby="analysis-title">
    <h2 id="analysis-title">Анализ</h2>
    <p>Учебный снимок · данные для разработки</p>
    {snapshot ? <AnalysisCharts snapshot={snapshot} network={network} />
      : <p role={error ? 'alert' : 'status'}>{error ? 'Не удалось загрузить учебный снимок.' : 'Загружаем учебный снимок…'}</p>}
  </section>
}
