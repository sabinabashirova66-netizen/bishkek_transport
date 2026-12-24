import { useCallback, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { Run, Snapshot } from '../api/types'
import { loadLevel, loadPercent, vehicleName } from '../data/vehicles'
import { numeric } from '../data/analysis'
import type { DashboardBootstrap } from '../data/dashboard'
import { linkedEvidence, problemLabels } from '../data/decisions'
import { fareSummary, observationSummary, qualityLabels as readingQuality, sourceLabel } from '../data/observations'
import { DispatcherCommands } from './DispatcherCommands'
import { DecisionPanel } from './DecisionPanel'
import { LiveMap, type MapSelection } from './LiveMap'
import { LineMetrics } from './TrainingDispatcher'

const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 })

export function DispatcherWorkspace({ data, demo, online, api, runId, run, snapshot, refresh }: {
  data?: DashboardBootstrap; demo: boolean; online: boolean; api: ApiClient; runId: string; run?: Run; snapshot?: Snapshot; refresh: () => void
}) {
  const [selection, setSelection] = useState<MapSelection | null>(null)
  const [alertId, setAlertId] = useState<string>()
  const selectObject = useCallback((value: MapSelection) => setSelection(value), [])
  const vehicle = selection?.kind === 'vehicle' ? snapshot?.vehicles.find((vehicle) => vehicle.vehicle_id === selection.id) : undefined
  const load = vehicle ? numeric(vehicle.load) : null
  const percent = vehicle ? loadPercent(load, vehicle.capacity) : null
  const lastStop = vehicle && snapshot?.measurements.reduce<Snapshot['measurements'][number] | undefined>((latest, row) => {
    if (row.vehicle_id !== vehicle.vehicle_id || row.trip_id !== vehicle.trip_id) return latest
    return !latest || Date.parse(row.arrival_at) >= Date.parse(latest.arrival_at) ? row : latest
  }, undefined)
  const fare = fareSummary(lastStop?.observation)
  const stopName = (id: string) => data?.network.stops.find((stop) => stop.id === id)?.name ?? id
  const delays = snapshot?.road_delays
  const longestDelay = delays?.reduce<NonNullable<Snapshot['road_delays']>[number] | undefined>(
    (longest, delay) => !longest || delay.extra_seconds > longest.extra_seconds ? delay : longest, undefined,
  )
  const selectedDelay = selection?.kind === 'traffic'
    ? delays?.find((delay) => delay.from_stop_id === selection.fromStopId && delay.to_stop_id === selection.toStopId)
    : undefined
  const roadDelay = selectedDelay ?? longestDelay
  const tripTime = (seconds: number) => `${Math.floor(seconds / 60)} мин ${String(seconds % 60).padStart(2, '0')} с`


  const routeId = snapshot?.route_id ?? data?.scenarios.items.find((scenario) => scenario.id === run?.scenario_id)?.route_id
  const route = data?.network.routes.find((item) => item.id === routeId)
  const lineName = route?.name ?? routeId ?? 'Линия прогона'
  const nameOfLine = (id: string) => data?.network.routes.find((line) => line.id === id)?.name ?? id
  const transferRun = Boolean(snapshot?.lines?.length)
  const delayedStopIntervals = roadDelay ? (snapshot?.measurements ?? []).flatMap((row) => {
    const minutes = numeric(row.headway_minutes)
    return row.stop_id === roadDelay.to_stop_id && minutes !== null ? [tripTime(Math.round(minutes * 60))] : []
  }).slice(-2) : []
  const formatInterval = (seconds: number | null) => seconds === null ? 'Ожидаем замер' : `${decimal.format(seconds / 60)} мин`
  const latestInterval = snapshot?.measurements.reduce<Snapshot['measurements'][number] | undefined>((latest, row) => {
    if (numeric(row.headway_minutes) === null) return latest
    return !latest || Date.parse(row.arrival_at) >= Date.parse(latest.arrival_at) ? row : latest
  }, undefined)
  const measuredInterval = latestInterval ? numeric(latestInterval.headway_minutes) : null
  const targetInterval = snapshot?.target_headway_seconds
  const loads = snapshot?.vehicles.flatMap((bus) => {
    const count = numeric(bus.load)
    return count === null || bus.capacity <= 0 ? [] : [count / bus.capacity * 100]
  }) ?? []
  const alerts = snapshot?.alerts ?? []
  const selectedAlert = alerts.find((alert) => alert.id === alertId)
  const alertEvidence = selectedAlert && snapshot ? linkedEvidence([selectedAlert.id], snapshot) : undefined
  const alertStops = selectedAlert?.stop_id ? [stopName(selectedAlert.stop_id)] : [...new Set(alertEvidence?.measurements
    .filter((row) => row.boardings.censored).map((row) => stopName(row.stop_id)))]
  const alertBuses = [...new Set([...(alertEvidence?.vehicles.map((bus) => bus.vehicle_id) ?? []),
    ...(alertEvidence?.measurements.map((row) => row.vehicle_id) ?? [])])]

  function selectAlert(id: string) {
    setAlertId(id)
    window.requestAnimationFrame(() => document.getElementById(`line-alert-${id}`)?.focus())
  }

  return <section className="line-workspace" aria-labelledby="overview-title">
    <div className="overview-heading">
      <h2 id="overview-title">Обзор линий</h2>
      {runId && <a href="#dispatcher-runs">Управление симуляцией ↓</a>}
    </div>
    {transferRun && <div className="line-overview">
    {snapshot?.lines?.map((line) => <article className="line-card api-line-card" key={line.route_id} aria-label={nameOfLine(line.route_id)}>
      <div className="line-select"><strong>{nameOfLine(line.route_id)}</strong></div>
      <dl className="line-metrics transfer-line-metrics">
        <div><dt>Машин на линии</dt><dd>{line.active_vehicle_count}</dd></div>
        <div><dt>Целевой интервал</dt><dd>{formatInterval(line.target_headway_seconds)}</dd></div>
        <div><dt>Интервал на первой остановке</dt><dd>{formatInterval(line.measured_headway_seconds)}</dd></div>
        {line.priority_score != null && <>
          <div><dt>Макс. загрузка</dt><dd>{line.max_load_ratio == null ? 'Нет данных' : `${decimal.format(line.max_load_ratio * 100)}%`}</dd></div>
          <div><dt>Приоритет</dt><dd>{decimal.format(line.priority_score)}</dd></div>
        </>}
      </dl>
      {line.donor_protected_reason && <p className="line-status critical">{line.donor_protected_reason}</p>}
      {line.priority_score != null && line.route_id === routeId && !line.donor_protected_reason
        && <p className="line-status stable">Защита донора · ограничений по линии нет</p>}
    </article>)}
    </div>}
    {!demo && !transferRun && <article className="line-card api-line-card" data-selected="true">
      <div className="line-select"><strong>{lineName}</strong></div>
      <div className="line-status-row">
        {alerts.map((alert) => <button key={alert.id} type="button" className="line-status critical"
          aria-pressed={alertId === alert.id} onClick={() => selectAlert(alert.id)}>{problemLabels[alert.kind]} ↗</button>)}
        {!alerts.length && <span className="line-status stable">{roadDelay ? 'Дорожная задержка' : loads.length ? 'Активных предупреждений нет' : 'Ожидаем наблюдения'}</span>}
      </div>
      <LineMetrics intervalLabel={measuredInterval !== null ? 'Интервал прибытия' : 'Целевой интервал'}
        interval={measuredInterval !== null ? `${decimal.format(measuredInterval)} мин` : targetInterval == null ? '—' : `${decimal.format(targetInterval / 60)} мин`}
        loadLabel="Макс. загрузка" load={loads.length ? `${decimal.format(Math.max(...loads))}%` : '—'}
        active={snapshot?.active_vehicle_count ?? '—'} reserve={snapshot?.available_reserve_count ?? '—'} />
    </article>}
    <div className="dispatcher-columns live-dispatcher">
      {!demo && !transferRun && selectedAlert && <section className="selected-line" aria-labelledby="selected-line-title" aria-live="polite">
        <p className="section-label">Выбранная линия</p><h2 id="selected-line-title">{lineName}</h2>
        {selectedAlert && <div className="line-cause">
          <strong>{selectedAlert.message}</strong>
          {alertBuses.length > 0 && <p>Автобусы · {alertBuses.map(vehicleName).join(', ')}</p>}
          {alertStops.length > 0 && <p>Остановки · {alertStops.join(', ')}</p>}
        </div>}
      </section>}
      <section className="map-card" aria-labelledby="map-title">
        <div className="card-heading"><h2 id="map-title">Карта направления</h2><span>На маркере автобуса · % занятых мест</span></div>
        {delays && <div className="road-status" data-delayed={Boolean(roadDelay)}>
          <strong>Дороги · симуляция</strong>
          {roadDelay ? <span>{!selectedDelay && delays.length > 1 ? 'Макс. задержка · ' : ''}
            {stopName(roadDelay.from_stop_id)} → {stopName(roadDelay.to_stop_id)} · <b>+{tripTime(roadDelay.extra_seconds)}</b>
            <small>Проезд сейчас · {tripTime(roadDelay.base_seconds)} → {tripTime(roadDelay.base_seconds + roadDelay.extra_seconds)}</small>
            {delayedStopIntervals.length === 2 && <small>Интервалы на остановке · {delayedStopIntervals.join(' и ')}
              {targetInterval != null && ` · цель ${tripTime(targetInterval)}`}</small>}
          </span> : <span>Задержек на маршруте нет</span>}
        </div>}
        <LiveMap onSelection={selectObject} demo={demo && !runId} snapshot={snapshot} />
        {vehicle && <div className="map-detail-panel">
          <h3>{vehicleName(vehicle.vehicle_id)}</h3>
          {vehicle.route_id && <p>Линия · {nameOfLine(vehicle.route_id)}</p>}
          <p>{percent === null ? 'Загрузка · Нет данных' : <>Занято мест <strong className="load-value" data-level={loadLevel(percent)}>{percent}%</strong> · {load} из {vehicle.capacity} мест</>}</p>
          <p>{lastStop?.observation ? observationSummary(lastStop.observation, vehicle.load)
            : `Источник: ${sourceLabel(vehicle.load.source)} · Качество: ${readingQuality[vehicle.load.confidence]}`}</p>
          {vehicle.next_stop_id && <p>Следующая остановка · {stopName(vehicle.next_stop_id)}</p>}
          {lastStop && <p>{stopName(lastStop.stop_id)} · вошли {numeric(lastStop.boardings) ?? 'Нет данных'} · вышли {numeric(lastStop.alightings) ?? 'Нет данных'}</p>}
          {fare && <p>{fare}</p>}
        </div>}
        {selection && 'title' in selection && <div className="map-detail-panel" aria-live="polite">
          <span className={`detail-kind kind-${selection.kind}`}>{selection.kind === 'stop' ? 'Остановка' : selection.kind === 'street' ? 'Улица' : 'Участок'}</span>
          <h3>{selection.title}</h3><p className="detail-subtitle">{selection.subtitle}</p>
          <ul>{selection.details.map((detail) => <li key={detail}>{detail}</li>)}</ul>
        </div>}
      </section>
      <div className="dispatch-sidebar">
      {snapshot && run?.run_mode !== 'automatic' && <DispatcherCommands canSend={transferRun} allowAssignment api={api} snapshot={snapshot} vehicle={vehicle}
        selectVehicle={(id) => setSelection(id ? { kind: 'vehicle', id } : null)} stopName={stopName}
        lineName={nameOfLine} online={online} refresh={refresh} />}
      <DecisionPanel api={api} runId={runId} snapshot={snapshot} demo={demo && !runId} network={data?.network} online={online} selectedAlertId={selectedAlert?.id} />
      </div>
    </div>
  </section>
}
