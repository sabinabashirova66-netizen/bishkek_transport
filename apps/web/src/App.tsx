import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiClient } from './api/client'
import { Driver } from './components/Driver'
import { DecisionPanel } from './components/DecisionPanel'
import { AnalysisCharts, DemoAnalysis } from './components/Analysis'
import { LiveMap, type MapSelection } from './components/LiveMap'
import { Comparison } from './components/Comparison'
import { Experiment } from './components/Experiment'
import { RunCatalog } from './components/RunCatalog'
import { RunControls } from './components/RunControls'
import { useLiveRun } from './data/live-run'
import { fareSummary, observationSummary, qualityLabels as readingQuality, sourceLabel } from './data/observations'
import { numeric } from './data/analysis'
import { decisionTime } from './data/decisions'
import type { ControlRequest, Run, RunCreate, Snapshot } from './api/types'
import { createDashboardDataSource, type DashboardBootstrap } from './data/dashboard'
type Mode = 'driver' | 'dispatcher'
type Tab = 'dispatcher' | 'analysis' | 'comparison' | 'catalog'
type ViewState = 'auto' | 'loading' | 'ready' | 'empty' | 'error' | 'offline'
type LoadState = { kind: 'loading' } | { kind: 'ready'; data: DashboardBootstrap } | { kind: 'empty'; data: DashboardBootstrap } | { kind: 'error'; message: string }
const tabs: Array<{ id: Tab; label: string }> = [{ id: 'dispatcher', label: 'Диспетчер' }, { id: 'analysis', label: 'Анализ' }, { id: 'comparison', label: 'Сравнение' }, { id: 'catalog', label: 'Каталог прогонов' }]
const previewStates: Array<{ id: ViewState; label: string }> = [{ id: 'auto', label: 'Автоматически' }, { id: 'loading', label: 'Загрузка' }, { id: 'ready', label: 'Рабочий вид' }, { id: 'empty', label: 'Нет данных' }, { id: 'error', label: 'Ошибка' }, { id: 'offline', label: 'Нет соединения' }]
function StatePanel({ kind, message, retry }: { kind: Exclude<ViewState, 'auto' | 'ready'>; message?: string; retry: () => void }) {
  const content = { loading: ['Загружаем рабочее пространство', 'Проверяем соединение, сценарии и готовность картографических данных.', '…'], empty: ['Данных пока нет', 'Выберите доступный сценарий или дождитесь его публикации сервером.', '○'], error: ['Не удалось загрузить данные', message ?? 'Сервер временно не отвечает. Повторите запрос.', '!'], offline: ['Соединение потеряно', 'Новые данные будут доступны после восстановления связи.', '↯'] }[kind]
  return <div className={`state-panel state-${kind}`} role={kind === 'error' || kind === 'offline' ? 'alert' : 'status'}><span className="status-icon" aria-hidden="true">{content[2]}</span><h2>{content[0]}</h2><p>{content[1]}</p>{kind !== 'loading' && <button className="button secondary" type="button" onClick={retry}>Повторить</button>}{kind === 'loading' && <div className="loading-line" aria-hidden="true" />}</div>
}
function DispatcherWorkspace({ data, demo, online, api, runId, snapshot }: {
  data?: DashboardBootstrap; demo: boolean; online: boolean; api: ApiClient; runId: string; snapshot?: Snapshot
}) {
  const [selection, setSelection] = useState<MapSelection | null>(null)
  const selectObject = useCallback((value: MapSelection) => setSelection(value), [])
  const vehicle = selection?.kind === 'vehicle' ? snapshot?.vehicles.find((vehicle) => vehicle.vehicle_id === selection.id) : undefined
  const load = vehicle ? numeric(vehicle.load) : null
  const lastStop = vehicle && snapshot?.measurements.reduce<Snapshot['measurements'][number] | undefined>((latest, row) => {
    if (row.vehicle_id !== vehicle.vehicle_id || row.trip_id !== vehicle.trip_id) return latest
    return !latest || Date.parse(row.arrival_at) >= Date.parse(latest.arrival_at) ? row : latest
  }, undefined)
  const fare = fareSummary(lastStop?.observation)
  const stopName = (id: string) => data?.network.stops.find((stop) => stop.id === id)?.name ?? id

  return <div className="workspace-grid">
    <section className="map-card" aria-labelledby="map-title">
      <div className="card-heading"><h2 id="map-title">Карта направления</h2></div>
      <LiveMap onSelection={selectObject} demo={demo && !runId} snapshot={snapshot} />
      {vehicle && <div className="map-detail-panel">
        <h3>Автобус {vehicle.vehicle_id}</h3>
        <p>{load === null ? 'Загрузка · Нет данных' : `Загрузка · ${load} из ${vehicle.capacity} пасс.`}</p>
        <p>{lastStop?.observation ? observationSummary(lastStop.observation, vehicle.load)
          : `Источник: ${sourceLabel(vehicle.load.source)} · Качество: ${readingQuality[vehicle.load.confidence]}`}</p>
        {vehicle.next_stop_id && <p>Следующая остановка · {stopName(vehicle.next_stop_id)}</p>}
        {lastStop && <p>{stopName(lastStop.stop_id)} · вошли {numeric(lastStop.boardings) ?? 'Нет данных'} · вышли {numeric(lastStop.alightings) ?? 'Нет данных'}</p>}
        {fare && <p>{fare}</p>}
      </div>}
      {selection && selection.kind !== 'vehicle' && <div className="map-detail-panel" aria-live="polite">
        <span className={`detail-kind kind-${selection.kind}`}>{selection.kind === 'stop' ? 'Остановка' : selection.kind === 'street' ? 'Улица' : 'Участок'}</span>
        <h3>{selection.title}</h3><p className="detail-subtitle">{selection.subtitle}</p>
        <ul>{selection.details.map((detail) => <li key={detail}>{detail}</li>)}</ul>
      </div>}
    </section>
    <DecisionPanel api={api} runId={runId} snapshot={snapshot} demo={demo && !runId} network={data?.network} online={online} />
  </div>
}

const apiUrl = import.meta.env.VITE_API_URL || '/api/v1'
const storageKey = `akzhar-runs:${apiUrl}`
const qualityLabels = { high: 'Высокое', medium: 'Среднее', low: 'Низкое', insufficient_data: 'Недостаточно данных' }
const transportLabels = { connecting: 'Подключаемся', stream: 'Поток событий', polling: 'Опрос API · восстанавливаем поток', offline: 'Соединение потеряно', finished: 'Поток событий закрыт' }

function savedRuns(): Run[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey) ?? '[]')
    return Array.isArray(value) ? value : []
  } catch { return [] }
}

export default function App() {
  const source = useMemo(() => createDashboardDataSource(), [])
  const api = useMemo(() => new ApiClient(apiUrl), [])
  const [mode, setMode] = useState<Mode>(() => new URLSearchParams(window.location.search).get('mode') === 'driver' ? 'driver' : 'dispatcher')
  const [groupId, setGroupId] = useState(() => new URLSearchParams(window.location.search).get('group_id')?.trim() ?? '')
  const [tab, setTab] = useState<Tab>(() => groupId ? 'comparison' : 'dispatcher')
  const [load, setLoad] = useState<LoadState>({ kind: 'loading' })
  const [online, setOnline] = useState(navigator.onLine)
  const [preview, setPreview] = useState<ViewState>('auto')
  const [requestKey, setRequestKey] = useState(0)
  const [runId, setRunId] = useState(() => new URLSearchParams(window.location.search).get('run_id')?.trim() ?? '')
  const [runs, setRuns] = useState(savedRuns)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')
  const operation = useRef(false)
  const clockRequest = useRef<Promise<Snapshot>>()
  const { snapshot, publish, refresh, error, transport } = useLiveRun(api, runId, online)
  const run = runs.find((item) => item.id === runId)

  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    window.addEventListener('online', update)
    window.addEventListener('offline', update)
    return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update) }
  }, [])
  useEffect(() => {
    if (!online) return
    let active = true
    setLoad((previous) => previous.kind === 'ready' ? previous : { kind: 'loading' })
    source.load().then((data) => {
      if (active) setLoad(data.scenarios.items.length ? { kind: 'ready', data } : { kind: 'empty', data })
    }).catch((failure: unknown) => {
      if (active) setLoad((previous) => previous.kind === 'ready' ? previous : {
        kind: 'error', message: failure instanceof Error ? failure.message : 'Произошла неизвестная ошибка',
      })
    })
    return () => { active = false }
  }, [online, source, requestKey])

  useEffect(() => {
    if (!runId || run || !online) return
    const controller = new AbortController()
    api.run(runId, controller.signal).then((value) => {
      if (!controller.signal.aborted) {
        setRuns((previous) => previous.some((item) => item.id === value.id) ? previous : [value, ...previous])
      }
    }).catch(() => { /* The snapshot reports connection and run lookup errors. */ })
    return () => controller.abort()
  }, [api, online, run, runId])

  const observedStatus = snapshot?.status
  const runSpeed = run?.speed ?? 1
  const drivesClock = Boolean(run && run.run_mode !== 'automatic')
  useEffect(() => {
    if (!online || !runId || !drivesClock || observedStatus !== 'running') return
    let timer: number | undefined
    const lifetime = new AbortController()

    async function tick() {
      if (lifetime.signal.aborted) return
      if (!operation.current && !clockRequest.current) {
        const request = api.advance(runId, { simulation_seconds: Math.max(1, Math.floor(runSpeed)) })
        clockRequest.current = request
        try {
          const next = await request
          if (!lifetime.signal.aborted) publish(next)
          if (next.status !== 'running') return
        } catch (failure) {
          if (!lifetime.signal.aborted) {
            setActionError(failure instanceof Error ? failure.message : 'Не удалось продвинуть время.')
            refresh()
          }
          return
        } finally {
          if (clockRequest.current === request) clockRequest.current = undefined
        }
      }
      if (!lifetime.signal.aborted) timer = window.setTimeout(() => { void tick() }, 1000)
    }

    function start() {
      timer = window.setTimeout(() => { void tick() }, 1000)
      return new Promise<void>((resolve) => lifetime.signal.addEventListener('abort', () => resolve(), { once: true }))
    }

    // Only one tab of this origin should drive the clock for the same run.
    if (navigator.locks) {
      void navigator.locks.request(`akzhar-run-${runId}`, { signal: lifetime.signal }, start).catch(() => {})
    } else {
      void start()
    }
    return () => {
      lifetime.abort()
      window.clearTimeout(timer)
    }
  }, [api, drivesClock, online, observedStatus, publish, refresh, runId, runSpeed])
  useEffect(() => {
    if (!observedStatus) return
    setRuns((previous) => {
      const entry = previous.find((item) => item.id === runId)
      if (!entry || entry.status === observedStatus || entry.status === 'completed' || entry.status === 'failed') return previous
      return previous.map((item) => item.id === runId ? { ...item, status: observedStatus } : item)
    })
  }, [runId, observedStatus])
  useEffect(() => { try { localStorage.setItem(storageKey, JSON.stringify(runs)) } catch { /* Storage is optional. */ } }, [runs])

  function saveRun(value: Run) {
    setRuns((previous) => [value, ...previous.filter((item) => item.id !== value.id)])
  }

  function selectRun(id: string) {
    setActionError('')
    setRunId(id)
    const url = new URL(window.location.href)
    url.searchParams.set('run_id', id)
    if (tab === 'catalog') url.searchParams.delete('group_id')
    window.history.replaceState(null, '', url)
  }

  function selectGroup(id: string) {
    const url = new URL(window.location.href)
    url.searchParams.set('group_id', id)
    if (tab === 'catalog') url.searchParams.delete('run_id')
    window.history.replaceState(null, '', url)
    setGroupId(id)
  }

  async function perform(action: () => Promise<void>, onError?: (failure: unknown) => boolean) {
    if (operation.current || !online) return
    operation.current = true
    setBusy(true)
    setActionError('')
    try {
      await clockRequest.current?.catch(() => {})
      await action()
    }
    catch (failure) {
      if (!onError?.(failure)) {
        setActionError(failure instanceof Error ? failure.message : 'Не удалось изменить состояние прогона.')
        refresh()
      }
    } finally {
      operation.current = false
      setBusy(false)
    }
  }

  const create = (body: RunCreate, onError: (failure: unknown) => boolean) => perform(async () => {
    const created = await api.createRun(body)
    saveRun(created)
    selectRun(created.id)
    setTab('dispatcher')
  }, onError)
  const control = (body: ControlRequest) => perform(async () => {
    saveRun(await api.control(runId, body))
    refresh()
  })
  const step = () => perform(async () => {
    publish(await api.advance(runId, { simulation_seconds: 60 }))
  })
  const shown = preview === 'auto' ? online ? load.kind : 'offline' : preview
  const data = load.kind === 'ready' || load.kind === 'empty' ? load.data : undefined
  const demo = source.kind === 'fixture'
  const retry = () => { setPreview('auto'); setRequestKey((value) => value + 1); refresh() }
  const showDispatcher = tab === 'dispatcher' && (shown === 'ready' || preview === 'auto')
  function selectMode(next: Mode) {
    setMode(next)
    const url = new URL(window.location.href)
    if (next === 'driver') url.searchParams.set('mode', next)
    else url.searchParams.delete('mode')
    window.history.replaceState(null, '', url)
  }

  return <div className={`app-shell mode-${mode}`}>
    <header className="mode-header">
      <div className="mode-brand"><span className="mode-mark" aria-hidden="true" /><strong>Ак-Жар</strong></div>
      <nav className="mode-switch" aria-label="Режим работы">
        <button type="button" aria-pressed={mode === 'driver'} onClick={() => selectMode('driver')}>Водитель</button>
        <button type="button" aria-label="Режим Диспетчер" aria-pressed={mode === 'dispatcher'} onClick={() => selectMode('dispatcher')}>Диспетчер</button>
      </nav>
    </header>
    {mode === 'driver' ? <Driver key={runId} runId={runId} snapshot={snapshot} network={data?.network} online={online} error={error} /> : <>
    <header className="topbar">
      <div className="brand"><h1>Диспетчерская · Ак-Жар</h1></div>
      <div className="header-status">
        <span className="simulation-badge">Симуляция</span>
        <div><span>Время сценария · Бишкек</span><strong>{snapshot ? decisionTime(snapshot.simulation_time) : '—'}</strong></div>
        <div><span>Качество данных</span><strong className="muted-value">{snapshot ? qualityLabels[snapshot.data_quality] : 'Нет данных'}</strong></div>
      </div>
    </header>
    <main>
      <nav className="tabs" aria-label="Разделы диспетчерской">{tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? 'active' : ''} aria-current={tab === item.id ? 'page' : undefined} onClick={() => setTab(item.id)}>{item.label}</button>)}</nav>
      {tab !== 'catalog' && (!demo || runId) && <RunControls key={runId} scenarios={demo ? [] : data?.scenarios.items ?? []} run={run} runId={runId}
        status={snapshot?.status ?? run?.status} disabled={busy || !online} create={create} selectRun={selectRun} control={control} step={step} />}
      {import.meta.env.DEV && demo && <label className="preview-control"><span>Состояние экрана</span><select value={preview} onChange={(event) => setPreview(event.target.value as ViewState)}>{previewStates.map((state) => <option value={state.id} key={state.id}>{state.label}</option>)}</select></label>}
      {tab !== 'catalog' && runId && <div className="run-connection" role="status">{transportLabels[transport]}</div>}
      {tab !== 'catalog' && (actionError || error && runId) && <p className="run-connection" role="alert">{actionError || error}</p>}
      <div className="content-area">
        {tab === 'catalog' && <RunCatalog api={api} scenarios={data?.scenarios.items ?? []} online={online}
          openRun={(id) => { selectRun(id); setTab('dispatcher') }}
          openGroup={(id) => { selectGroup(id); setTab('comparison') }} />}
        {tab === 'dispatcher' && shown !== 'ready' && <StatePanel kind={shown as Exclude<ViewState, 'auto' | 'ready'>} message={load.kind === 'error' ? load.message : undefined} retry={retry} />}
        {showDispatcher && <DispatcherWorkspace key={runId} data={data} demo={demo} online={online} api={api} runId={runId} snapshot={snapshot} />}
        {tab === 'analysis' && (import.meta.env.DEV && demo && !runId ? <DemoAnalysis network={data?.network} /> :
          <section className="analysis-workspace run-analysis" aria-labelledby="analysis-title">
            <h2 id="analysis-title">Анализ</h2>
            {snapshot ? <><p>Прогон · {snapshot.run_id}</p><AnalysisCharts key={runId} snapshot={snapshot} network={data?.network} /></>
              : <p role="status">{runId && !error ? 'Загружаем снимок прогона…' : 'Откройте прогон, чтобы увидеть измерения.'}</p>}
          </section>)}
        {tab === 'comparison' && <>
          <Experiment api={api} groupId={groupId} selectGroup={selectGroup} scenarios={data?.scenarios.items ?? []} online={online} />
          <Comparison api={api} runs={runs} online={online} />
        </>}
      </div>
      <footer className="page-footer"><span>Источник данных · {demo && !runId ? 'учебный адаптер интерфейса' : 'API проекта'}</span><span>Часовой пояс · Бишкек</span></footer>
    </main>
    </>}
  </div>
}
