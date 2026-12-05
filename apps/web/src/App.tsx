import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiClientError } from './api/client'
import { DecisionPanel } from './components/DecisionPanel'
import { Analysis } from './components/Analysis'
import { LiveMap, type MapSelection } from './components/LiveMap'
import { createDashboardDataSource, type DashboardBootstrap } from './data/dashboard'
type Tab = 'dispatcher' | 'analysis' | 'comparison'
type ViewState = 'auto' | 'loading' | 'ready' | 'empty' | 'error' | 'offline'
type LoadState = { kind: 'loading' } | { kind: 'ready'; data: DashboardBootstrap } | { kind: 'empty'; data: DashboardBootstrap } | { kind: 'error'; message: string }
const tabs: Array<{ id: Tab; label: string }> = [{ id: 'dispatcher', label: 'Диспетчер' }, { id: 'analysis', label: 'Анализ' }, { id: 'comparison', label: 'Сравнение' }]
const previewStates: Array<{ id: ViewState; label: string }> = [{ id: 'auto', label: 'Автоматически' }, { id: 'loading', label: 'Загрузка' }, { id: 'ready', label: 'Рабочий вид' }, { id: 'empty', label: 'Нет данных' }, { id: 'error', label: 'Ошибка' }, { id: 'offline', label: 'Нет соединения' }]
function StatePanel({ kind, message, retry }: { kind: Exclude<ViewState, 'auto' | 'ready'>; message?: string; retry: () => void }) {
  const content = { loading: ['Загружаем рабочее пространство', 'Проверяем соединение, сценарии и готовность картографических данных.', '…'], empty: ['Данных пока нет', 'Выберите доступный сценарий или дождитесь его публикации сервером.', '○'], error: ['Не удалось загрузить данные', message ?? 'Сервер временно не отвечает. Повторите запрос.', '!'], offline: ['Соединение потеряно', 'Новые данные будут доступны после восстановления связи.', '↯'] }[kind]
  return <div className={`state-panel state-${kind}`} role={kind === 'error' || kind === 'offline' ? 'alert' : 'status'}><span className="status-icon" aria-hidden="true">{content[2]}</span><h2>{content[0]}</h2><p>{content[1]}</p>{kind !== 'loading' && <button className="button secondary" type="button" onClick={retry}>Повторить</button>}{kind === 'loading' && <div className="loading-line" aria-hidden="true" />}</div>
}
function EmptyWorkspace({ title, text }: { title: string; text: string }) { return <div className="workspace-empty"><span aria-hidden="true">◇</span><h2>{title}</h2><p>{text}</p></div> }
function DispatcherWorkspace({ data, demo, online }: { data?: DashboardBootstrap; demo: boolean; online: boolean }) {
  const [selection, setSelection] = useState<MapSelection | null>(null)
  const selectObject = useCallback((value: MapSelection) => setSelection(value), [])
  return <div className="workspace-grid">
    <DecisionPanel demo={demo} network={data?.network} online={online} />
    <section className="map-card" aria-labelledby="map-title">
      <div className="card-heading"><h2 id="map-title">Карта направления</h2><span className="quiet-badge map-ready-badge">Локальный вектор</span></div>
      <LiveMap onSelection={selectObject} demo={demo} />
      <div className="map-footer"><span>OSM-вектор · доступен без сети</span>{import.meta.env.DEV && demo && <span>Автобусы · учебная телеметрия</span>}</div>
      {selection && <div className="map-detail-panel" aria-live="polite">
        <span className={`detail-kind kind-${selection.kind}`}>{selection.kind === 'stop' ? 'Остановка' : selection.kind === 'street' ? 'Улица' : 'Участок / транспорт'}</span>
        <h3>{selection.title}</h3><p className="detail-subtitle">{selection.subtitle}</p>
        <ul>{selection.details.map((detail) => <li key={detail}>{detail}</li>)}</ul>
      </div>}
    </section>
  </div>
}

export default function App() {
  const source = useMemo(() => createDashboardDataSource(), [])
  const [tab, setTab] = useState<Tab>('dispatcher'); const [load, setLoad] = useState<LoadState>({ kind: 'loading' }); const [online, setOnline] = useState(navigator.onLine); const [preview, setPreview] = useState<ViewState>('auto'); const [requestKey, setRequestKey] = useState(0)
  useEffect(() => { const update = () => setOnline(navigator.onLine); window.addEventListener('online', update); window.addEventListener('offline', update); return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update) } }, [])
  useEffect(() => { let active = true; setLoad({ kind: 'loading' }); source.load().then((data) => { if (active) setLoad(data.scenarios.items.length ? { kind: 'ready', data } : { kind: 'empty', data }) }).catch((error: unknown) => { if (active) setLoad({ kind: 'error', message: error instanceof ApiClientError ? error.message : 'Произошла неизвестная ошибка' }) }); return () => { active = false } }, [source, requestKey])
  let shown: ViewState = preview === 'auto' ? (online ? load.kind : 'offline') : preview; const fixture = load.kind === 'ready' || load.kind === 'empty' ? load.data : undefined; if (shown === 'ready' && !fixture) shown = 'empty'; const retry = () => { setPreview('auto'); setRequestKey((value) => value + 1) }
  const showDispatcher = tab === 'dispatcher' && (shown === 'ready' || (preview === 'auto' && !!fixture))
  return <div className="app-shell"><header className="topbar"><div className="brand"><span className="brand-mark" aria-hidden="true">АЖ</span><div><p>Транспортная панель</p><h1>Диспетчерская · Ак-Жар</h1></div></div><div className="header-status"><span className="simulation-badge">Симуляция</span><div><span>Время сценария</span><strong>Не запущен</strong></div><div><span>Качество данных</span><strong className="muted-value">Нет данных</strong></div><button className="round-button" type="button" disabled aria-label="Запустить симуляцию">▶</button></div></header><main><nav className="tabs" aria-label="Разделы диспетчерской">{tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? 'active' : ''} aria-current={tab === item.id ? 'page' : undefined} onClick={() => setTab(item.id)}>{item.label}</button>)}</nav>{tab !== 'analysis' && <section className="filters" aria-label="Фильтры"><label><span>Маршрут</span><select disabled><option>№ 31 · ожидает данных</option></select></label><label><span>Направление</span><select disabled><option>Ак-Жар → ул. Ибраимова</option></select></label><label><span>Период</span><select disabled><option>Утро · не запущено</option></select></label><label><span>Сценарий</span><select value={fixture?.scenarios.items[0]?.id ?? ''} disabled={!fixture}><option value={fixture?.scenarios.items[0]?.id ?? ''}>{fixture?.scenarios.items[0]?.title ?? 'Нет доступных сценариев'}</option></select></label><label><span>Политика</span><select disabled><option>Фиксированный выпуск</option></select></label>{import.meta.env.DEV && <label className="preview-control"><span>Состояние экрана</span><select value={preview} onChange={(event) => setPreview(event.target.value as ViewState)}>{previewStates.map((state) => <option value={state.id} key={state.id}>{state.label}</option>)}</select></label>}</section>}<div className="content-area">{tab !== 'analysis' && !showDispatcher && shown !== 'ready' && <StatePanel kind={shown as Exclude<ViewState, 'auto' | 'ready'>} message={load.kind === 'error' ? load.message : undefined} retry={retry} />}{showDispatcher && <DispatcherWorkspace data={fixture} demo={source.kind === 'fixture'} online={online} />}{tab === 'analysis' && <Analysis network={fixture?.network} demo={source.kind === 'fixture'} online={online} />}{shown === 'ready' && tab === 'comparison' && <EmptyWorkspace title="Пока нечего сравнивать" text="Завершите сопоставимые прогоны с одинаковыми сценарием и начальным значением генератора. Итоговые показатели рассчитает серверная часть." />}</div><footer className="page-footer"><span>Источник данных: {source.kind === 'fixture' ? 'учебный адаптер интерфейса' : 'интерфейс сервера проекта'}</span><span>Все времена будут показаны в часовом поясе Бишкека</span></footer></main></div>
}
