import { useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { DriverCommand, Network, Snapshot } from '../api/types'
import { executionLabels } from '../data/decisions'
import { numeric } from '../data/analysis'

const demoHold: DriverCommand = {
  id: 'demo', kind: 'HOLD', vehicle_id: 'bus-02', trip_id: 'demo-trip', stop_id: 'demo-stop',
  seconds: 60, execution_status: 'pending',
}

function Interval({ label, seconds }: { label: string; seconds?: number | null }) {
  const time = seconds == null ? null : Math.round(seconds)
  return <div className="driver-interval">
    <dt>{label}</dt>
    <dd>{time === null ? <span aria-label="Нет измерения">—</span> : <>
      {Math.floor(time / 60)}<small>мин</small> {String(time % 60).padStart(2, '0')}<small>с</small>
    </>}</dd>
  </div>
}

function holdText(seconds: number) {
  return `Подождите ${seconds} с на остановке`
}

function CommandDialog({ title, stop, canConfirm, active, demo, busy, error, onStop, onConfirm, onClose }: {
  title: string; stop: string; canConfirm: boolean; active: boolean; demo: boolean; busy: boolean; error: string
  onStop: () => void; onConfirm: () => void; onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  return <dialog ref={dialog} className="driver-dialog" aria-labelledby="driver-command-title" onCancel={onClose}>
    <div className="driver-dialog-body">
      <p className="driver-label">{demo ? 'Демонстрационная команда' : 'Команда диспетчера'}</p>
      <h2 id="driver-command-title">{title}</h2>
      <p className="driver-command-stop">{stop}</p>
      <p role="status">{!active ? 'Команда больше недоступна.' : canConfirm
        ? 'Подтвердите получение команды.'
        : 'Подтверждение доступно после остановки в указанном месте.'}</p>
      {demo && !canConfirm && <button type="button" className="driver-secondary" onClick={onStop}>Смоделировать остановку</button>}
      <button type="button" className="driver-confirm" disabled={!canConfirm || busy} onClick={onConfirm}>Подтвердить получение</button>
      <button type="button" className="driver-secondary" onClick={onClose}>Вернуться к рейсу</button>
      {error && <p role="alert">{error}</p>}
    </div>
  </dialog>
}

export function Driver({ api, refresh, runId, snapshot, network, online, error }: {
  api: ApiClient; refresh: () => void; runId: string; snapshot?: Snapshot; network?: Network; online: boolean; error: string
}) {
  const demo = !runId
  const [busId, setBusId] = useState(() => new URLSearchParams(window.location.search).get('vehicle_id') ?? '')
  const [opened, setOpened] = useState<DriverCommand | null>(null)
  const [receiptIds, setReceiptIds] = useState<string[]>([])
  const [receiptError, setReceiptError] = useState('')
  const [busy, setBusy] = useState(false)
  const confirming = useRef(false)
  const [demoStopped, setDemoStopped] = useState(false)
  const [confirmed, setConfirmed] = useState<string[]>(() => {
    try {
      const value: unknown = JSON.parse(sessionStorage.getItem('akzhar-driver-confirmed') ?? '[]')
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
    } catch { return [] }
  })
  const vehicles = snapshot?.vehicles ?? []
  const vehicle = busId ? vehicles.find((bus) => bus.vehicle_id === busId)
    : vehicles.find((bus) => bus.trip_id) ?? vehicles[0]
  useEffect(() => {
    if (!busId && vehicle?.trip_id) setBusId(vehicle.vehicle_id)
  }, [busId, vehicle])

  const latest = vehicle?.trip_id ? snapshot?.measurements.reduce<Snapshot['measurements'][number] | undefined>((previous, measurement) => {
    if (measurement.vehicle_id !== vehicle.vehicle_id || measurement.trip_id !== vehicle.trip_id) return previous
    return !previous || Date.parse(measurement.arrival_at) >= Date.parse(previous.arrival_at) ? measurement : previous
  }, undefined) : undefined
  const current = latest ? numeric(latest.headway_minutes) : null
  const routeId = vehicle?.route_id ?? snapshot?.route_id
  const lineName = (id: string) => network?.routes.find((line) => line.id === id)?.name ?? id
  const line = demo ? '31' : routeId?.match(/^route-(\d+)(?:-|$)/)?.[1] ?? (routeId ? lineName(routeId) : '—')
  const lineState = snapshot?.lines?.find((item) => item.route_id === routeId)
  const stopName = (id: string) => demo ? 'Улица Элебесова' : network?.stops.find((stop) => stop.id === id)?.name ?? id
  const commands = snapshot?.driver_commands?.filter((item) => item.vehicle_id === vehicle?.vehicle_id) ?? []
  const received = (item: DriverCommand) => Boolean(demo ? confirmed.includes(item.id) : item.acknowledged_at || receiptIds.includes(item.id))
  const command = demo ? demoHold : commands.find((item) => item.execution_status === 'pending') ?? commands[0]
  const isConfirmed = command ? received(command) : false
  const atCommandStop = Boolean(command?.kind === 'HOLD'
    && (demo ? demoStopped || isConfirmed : vehicle?.stopped_at_id === command.stop_id && vehicle.trip_id === command.trip_id))
  const stale = !demo && (!online || Boolean(error))
  const terminal = snapshot?.status === 'completed' || snapshot?.status === 'failed'
  let instruction = 'Загружаем данные'
  if (stale) instruction = 'Данные недоступны'
  else if (terminal) instruction = 'Прогон завершён'
  else if (atCommandStop && command) instruction = isConfirmed ? 'Оставайтесь на остановке' : holdText(command.seconds)
  else if (command?.kind === 'TRANSFER' && command.execution_status === 'pending') instruction = `Завершите рейс до остановки «${stopName(command.stop_id)}»`
  else if (demo || vehicle?.next_stop_id) instruction = 'Следуйте по маршруту'
  else if (vehicle?.trip_id) instruction = 'Конечная остановка'
  else if (snapshot) instruction = 'Ожидайте начала рейса'
  const nextStop = demo ? stopName(demoHold.stop_id) : vehicle?.next_stop_id ? stopName(vehicle.next_stop_id) : '—'
  const openCommand = demo ? (opened ? demoHold : undefined) : commands.find((item) => item.id === opened?.id)
  const activeCommand = Boolean(openCommand && !stale && !received(openCommand))
  const canConfirm = activeCommand && (openCommand?.source_route_id || atCommandStop
    || !demo && !snapshot?.driver_holds?.some((hold) => hold.id === opened?.id))
  const title = (item: DriverCommand) => item.kind === 'HOLD'
    ? holdText(item.seconds)
    : `Перейдите на линию ${lineName(item.destination_route_id ?? '')} после завершения рейса`

  function selectBus(id: string) {
    setBusId(id)
    const url = new URL(window.location.href)
    url.searchParams.set('vehicle_id', id)
    window.history.replaceState(null, '', url)
  }

  function open(item: DriverCommand) {
    setReceiptError('')
    setOpened(item)
  }

  async function confirm() {
    if (!openCommand || !canConfirm || confirming.current) return
    if (demo) {
      const next = [...confirmed, openCommand.id]
      setConfirmed(next)
      try { sessionStorage.setItem('akzhar-driver-confirmed', JSON.stringify(next)) } catch { /* Optional demo storage. */ }
      setOpened(null)
      return
    }
    confirming.current = true
    setBusy(true)
    setReceiptError('')
    try {
      const result = await api.acknowledgeCommand(runId, openCommand.id, openCommand.vehicle_id)
      setReceiptIds((ids) => [...ids, result.id])
      setOpened(null)
      refresh()
    } catch (failure) {
      setReceiptError(failure instanceof Error ? failure.message : 'Не удалось подтвердить получение.')
    } finally {
      confirming.current = false
      setBusy(false)
    }
  }

  return <main className="driver-workspace">
    <div className="driver-heading">
      <h1>Рейс</h1>
      <span className="driver-source">{demo ? 'Демонстрационные данные' : stale ? 'Нет связи с прогоном' : 'Данные симуляции'}</span>
    </div>
    <section className="driver-instruction" data-hold={atCommandStop && !stale} aria-label="Указание">
      <span className="driver-indicator" aria-hidden="true" />
      <div><p className="driver-label">Сейчас</p><h2 role="status">{instruction}</h2></div>
    </section>
    <dl className="driver-details">
      <div className="driver-identity">
        <dt className="driver-label">Линия</dt><dd>{line}</dd>
      </div>
      <div className="driver-identity">
        <dt className="driver-label">{demo || vehicles.length <= 1 ? 'Автобус' : <label htmlFor="driver-bus">Автобус</label>}</dt>
        <dd>{!demo && vehicles.length > 1 ? <select id="driver-bus" value={vehicle?.vehicle_id} onChange={(event) => selectBus(event.target.value)}>
          {!vehicle && <option value={busId}>Автобус отсутствует</option>}
          {vehicles.map((bus) => <option key={bus.vehicle_id}>{bus.vehicle_id}</option>)}
        </select> : demo ? demoHold.vehicle_id : vehicle?.vehicle_id ?? '—'}</dd>
      </div>
      <div className="driver-stop">
        <dt className="driver-label">Следующая остановка</dt><dd>{nextStop}</dd>
      </div>
    </dl>
    <section className="driver-metrics" aria-labelledby="driver-interval-title">
      <h2 id="driver-interval-title">Интервал</h2>
      <dl>
        <Interval label="Целевой" seconds={demo ? 240 : lineState?.target_headway_seconds ?? snapshot?.target_headway_seconds} />
        <Interval label="Текущий" seconds={demo ? 180 : current === null ? null : current * 60} />
      </dl>
      <p>{stale ? 'Последний полученный снимок' : demo ? 'Пример замера на остановке' : latest ? `Замер · ${stopName(latest.stop_id)}` : 'Замер на остановке ещё недоступен'}</p>
    </section>
    <section className="driver-inbox" aria-labelledby="driver-inbox-title">
      <div><h2 id="driver-inbox-title">Команда диспетчера</h2>
        {demo || !commands.length ? <p role="status">{isConfirmed ? 'Получение подтверждено' : command ? 'Откройте на остановке' : 'Нет новой команды'}</p>
          : commands.map((item) => <article key={item.id} className="driver-command-entry">
            <h3>{title(item)}</h3>
            <p>{stopName(item.stop_id)}</p>
            <p role="status">{received(item) ? 'Получение подтверждено' : 'Ожидает подтверждения'}</p>
            <p>Исполнение · {executionLabels[item.execution_status]}</p>
            {!received(item) && !stale && <button className="driver-secondary" type="button" onClick={() => open(item)}>Открыть</button>}
          </article>)}
      </div>
      {demo && !isConfirmed && <button className="driver-secondary" type="button" onClick={() => open(demoHold)}>Открыть</button>}
    </section>
    {demo && <p className="driver-demo-note">Для данных симуляции откройте прогон в режиме «Диспетчер» и вернитесь сюда.</p>}
    {opened && <CommandDialog title={title(opened)} stop={stopName(opened.stop_id)} active={activeCommand}
      canConfirm={Boolean(canConfirm)} demo={demo} busy={busy} error={receiptError}
      onStop={() => setDemoStopped(true)} onConfirm={() => void confirm()} onClose={() => setOpened(null)} />}
  </main>
}
