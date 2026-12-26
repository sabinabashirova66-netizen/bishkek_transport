import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiClientError, type ApiClient } from '../api/client'
import type { DriverCommand, DriverView, Network } from '../api/types'
import { executionLabels } from '../data/decisions'
import { vehicleName } from '../data/vehicles'
import { LiveMap, type MapSelection } from './LiveMap'

export function Driver({ api, onSessionExpired }: { api: ApiClient; onSessionExpired: () => void }) {
  const [reading, setReading] = useState<{ view: DriverView; receivedAt: number }>()
  const [network, setNetwork] = useState<Network>()
  const [offline, setOffline] = useState(false)
  const [now, setNow] = useState(Date.now)
  const [wake, setWake] = useState(0)
  const refresh = useRef<() => void>()

  useEffect(() => {
    const lifetime = new AbortController()
    let timer: number | undefined
    let inFlight = false
    async function poll() {
      if (lifetime.signal.aborted || inFlight) return
      clearTimeout(timer)
      inFlight = true
      try {
        const view = await api.driverSnapshot(AbortSignal.any([lifetime.signal, AbortSignal.timeout(3500)]))
        if (!lifetime.signal.aborted) {
          const receivedAt = Date.now()
          setReading({ view, receivedAt })
          setNow(receivedAt)
          setOffline(false)
        }
      } catch (failure) {
        if (lifetime.signal.aborted) return
        if (failure instanceof ApiClientError && failure.status === 401) {
          onSessionExpired()
          return
        }
        setOffline(true)
      } finally {
        inFlight = false
        if (!lifetime.signal.aborted) timer = window.setTimeout(() => void poll(), 850)
      }
    }
    refresh.current = () => void poll()
    const disconnected = () => setOffline(true)
    const reconnected = () => setWake((value) => value + 1)
    const ageTimer = window.setInterval(() => setNow(Date.now()), 1000)
    window.addEventListener('offline', disconnected)
    window.addEventListener('online', reconnected)
    void poll()
    return () => {
      lifetime.abort()
      clearTimeout(timer)
      clearInterval(ageTimer)
      window.removeEventListener('offline', disconnected)
      window.removeEventListener('online', reconnected)
      refresh.current = undefined
    }
  }, [api, onSessionExpired])

  useEffect(() => {
    if (network || offline) return
    let active = true
    api.network().then((value) => { if (active) setNetwork(value) }).catch(() => {})
    return () => { active = false }
  }, [api, network, offline, wake])

  const age = reading ? Math.max(0, Math.floor((now - reading.receivedAt) / 1000)) : undefined
  const connection = offline && <p className="driver-connection" role="alert">Нет связи
    {age === undefined ? ' · снимок ещё не получен' : ` · последний снимок ${age} с назад`}
  </p>

  if (!reading?.view.run_id) return <main className="driver-workspace">
    {connection}
    <div className="driver-heading">
      <h1>{reading ? 'Рейс ещё не назначен' : 'Загружаем рейс'}</h1>
    </div>
    {reading && <p>{vehicleName(reading.view.vehicle_id)} · ожидайте назначения диспетчером.</p>}
  </main>

  return <DriverTrip key={reading.view.run_id} api={api} view={reading.view} network={network} offline={offline}
    connection={connection} refresh={() => refresh.current?.()} />
}

function DriverTrip({ api, view, network, offline, connection, refresh }: {
  api: ApiClient; view: DriverView; network?: Network; offline: boolean
  connection: React.ReactNode; refresh: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirmed, setConfirmed] = useState<string[]>([])
  const [selectedBus, setSelectedBus] = useState('')
  const selectBus = useCallback((selection: MapSelection) => {
    if (selection.kind === 'vehicle') setSelectedBus(selection.id)
  }, [])
  const vehicle = view.vehicle
  const tripNumber = /-trip-(\d+)$/.exec(vehicle?.trip_id ?? '')?.[1]
  const route = (id?: string | null) => network?.routes.find((item) => item.id === id)?.name ?? id ?? '—'
  const stop = (id?: string | null) => network?.stops.find((item) => item.id === id)?.name ?? '—'
  const terminal = view.status === 'completed' || view.status === 'failed'
  const command = view.commands.find((item) => item.execution_status === 'pending')
    ?? view.commands.find((item) => !item.acknowledged_at)
  const received = (item: DriverCommand) => Boolean(item.acknowledged_at || confirmed.includes(item.id))
  const commandTitle = (item: DriverCommand) => {
    switch (item.kind) {
      case 'HOLD': return 'Удержание'
      case 'TRANSFER': return 'Перевод на другую линию'
      case 'RETURN_TRANSFER': return `Возврат на исходную линию ${route(item.destination_route_id)}`
    }
  }
  const details = (item: DriverCommand) => {
    switch (item.kind) {
      case 'HOLD': return `${stop(item.stop_id)} · дополнительная пауза ${item.seconds} с`
      case 'TRANSFER': return `${stop(item.stop_id)} · переход на ${route(item.destination_route_id)} после завершения рейса`
      case 'RETURN_TRANSFER': return `${stop(item.stop_id)} · точка возврата`
    }
  }
  const nearestStop = vehicle?.stopped_at_id ?? vehicle?.next_stop_id
  const departure = !terminal ? vehicle?.departure_seconds : undefined
  const activeHold = !terminal && command?.kind === 'HOLD' && command.execution_status === 'pending'
  const selected = selectedBus === view.vehicle_id || view.peers.some((peer) => peer.vehicle_id === selectedBus)
  const history = view.commands.filter((item) => item.id !== command?.id)

  async function confirm(item: DriverCommand) {
    if (!view.run_id || offline || busy || received(item)) return
    setBusy(true)
    setError('')
    try {
      const receipt = await api.acknowledgeCommand(view.run_id, item.id, view.vehicle_id)
      setConfirmed((items) => [...items, receipt.id])
      refresh()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось подтвердить получение.')
    } finally {
      setBusy(false)
    }
  }

  function showStatus(item: DriverCommand) {
    return <div className="driver-command-status">
      <span>{received(item) ? 'Получение подтверждено' : 'Ожидает подтверждения'}</span>
      <span>Исполнение · {executionLabels[item.execution_status]}</span>
    </div>
  }

  return <main className="driver-workspace">
    {connection}
    <section className="driver-brief" aria-label="Текущий рейс">
      <div className="driver-brief-top">
        <div className="driver-brief-meta"><strong>{route(view.route_id)}</strong><span>{vehicleName(view.vehicle_id)}</span>
          {tripNumber && <span className="driver-trip-number">Рейс № {tripNumber}</span>}
        </div>
        <p className="driver-label">{terminal ? 'Учебная симуляция завершена' : nearestStop ? 'Ближайшая остановка' : 'Текущий рейс'}</p>
        <h1>{nearestStop ? stop(nearestStop) : vehicle?.trip_id ? 'Конечная остановка' : 'Ожидайте рейса'}</h1>
      </div>
      <div className="driver-instruction" data-hold={activeHold}>
        <div>
          <p className="driver-label">{command ? 'Команда диспетчера' : 'Сейчас'}</p>
          <h2>{command ? commandTitle(command)
            : terminal ? 'Прогон завершён' : vehicle?.trip_id ? 'Следуйте по маршруту' : 'Ожидайте отправления'}</h2>
          {command && <p className="driver-command-detail">{details(command)}</p>}
        </div>
        {departure != null && <div className="driver-departure">
          <p>До отправления по симуляции</p><strong>{departure} <small>с</small></strong>
        </div>}
        {command && showStatus(command)}
        {command && !received(command) && <button type="button" className="driver-confirm" disabled={offline || busy}
          onClick={() => void confirm(command)}>Подтвердить получение</button>}
        {error && <p role="alert">{error}</p>}
      </div>
    </section>

    <section className="driver-map map-card" aria-label="Автобусы на вашей линии">
      <LiveMap demo={false} driverView={view} driverHoldStopId={activeHold ? command?.stop_id : undefined}
        onSelection={selectBus} />
      {selected && <p className="driver-map-note" role="status">{vehicleName(selectedBus)}</p>}
      {!vehicle?.position && <p className="driver-map-note">Местоположение вашего автобуса пока недоступно.</p>}
    </section>

    {history.length > 0 && <details className="driver-history">
      <summary>История команд</summary>
      {history.map((item) => <article key={item.id}>
        {item.kind === 'RETURN_TRANSFER' && <strong>{commandTitle(item)}</strong>}
        <div>{details(item)}</div>
        {showStatus(item)}
        {!received(item) && <button type="button" className="driver-secondary" disabled={offline || busy}
          onClick={() => void confirm(item)}>Подтвердить получение</button>}
      </article>)}
    </details>}
  </main>
}
