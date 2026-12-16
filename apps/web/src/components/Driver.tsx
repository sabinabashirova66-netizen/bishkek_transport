import { useEffect, useRef, useState } from 'react'
import type { DriverHold, Network, Snapshot } from '../api/types'
import { numeric } from '../data/analysis'

const demoHold: DriverHold = { id: 'demo', vehicle_id: 'bus-02', stop_id: 'demo-stop', seconds: 60 }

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

function CommandDialog({ command, stop, canConfirm, active, demo, onStop, onConfirm, onClose }: {
  command: DriverHold; stop: string; canConfirm: boolean; active: boolean; demo: boolean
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
      <h2 id="driver-command-title">{holdText(command.seconds)}</h2>
      <p className="driver-command-stop">{stop}</p>
      <p role="status">{!active ? 'Команда больше недоступна.' : canConfirm
        ? 'Автобус на указанной остановке. Подтвердите получение.'
        : 'Подтверждение доступно после остановки в указанном месте.'}</p>
      {demo && !canConfirm && <button type="button" className="driver-secondary" onClick={onStop}>Смоделировать остановку</button>}
      <button type="button" className="driver-confirm" disabled={!canConfirm} onClick={onConfirm}>Подтвердить получение</button>
      <button type="button" className="driver-secondary" onClick={onClose}>Вернуться к рейсу</button>
      {!demo && <p className="driver-local-note">Отметка о получении сохраняется в этой вкладке.</p>}
    </div>
  </dialog>
}

export function Driver({ runId, snapshot, network, online, error }: {
  runId: string; snapshot?: Snapshot; network?: Network; online: boolean; error: string
}) {
  const demo = !runId
  const [busId, setBusId] = useState('')
  const [opened, setOpened] = useState<DriverHold | null>(null)
  const [demoStopped, setDemoStopped] = useState(false)
  const [confirmed, setConfirmed] = useState<string[]>(() => {
    try {
      const value: unknown = JSON.parse(sessionStorage.getItem('akzhar-driver-confirmed') ?? '[]')
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
    } catch { return [] }
  })
  const vehicles = snapshot?.vehicles ?? []
  const vehicle = vehicles.find((bus) => bus.vehicle_id === busId) ?? vehicles.find((bus) => bus.trip_id) ?? vehicles[0]
  useEffect(() => {
    if (!busId && vehicle?.trip_id) setBusId(vehicle.vehicle_id)
  }, [busId, vehicle])

  const latest = vehicle?.trip_id ? snapshot?.measurements.reduce<Snapshot['measurements'][number] | undefined>((previous, measurement) => {
    if (measurement.vehicle_id !== vehicle.vehicle_id || measurement.trip_id !== vehicle.trip_id) return previous
    return !previous || Date.parse(measurement.arrival_at) >= Date.parse(previous.arrival_at) ? measurement : previous
  }, undefined) : undefined
  const current = latest ? numeric(latest.headway_minutes) : null
  const route = network?.routes.find((line) => line.id === snapshot?.route_id)
  const line = demo ? '31' : snapshot?.route_id?.match(/^route-(\d+)(?:-|$)/)?.[1] ?? route?.name ?? snapshot?.route_id ?? '—'
  const stopName = (id: string) => demo ? 'Улица Элебесова' : network?.stops.find((stop) => stop.id === id)?.name ?? id
  const command = demo ? demoHold : snapshot?.driver_holds?.find((hold) => hold.vehicle_id === vehicle?.vehicle_id)
  const isConfirmed = command ? confirmed.includes(command.id) : false
  const atCommandStop = Boolean(command && (demo ? demoStopped || isConfirmed : vehicle?.stopped_at_id === command.stop_id))
  const stale = !demo && (!online || Boolean(error))
  const terminal = snapshot?.status === 'completed' || snapshot?.status === 'failed'
  let instruction = 'Загружаем данные'
  if (stale) instruction = 'Данные недоступны'
  else if (terminal) instruction = 'Прогон завершён'
  else if (atCommandStop && command) instruction = isConfirmed ? 'Оставайтесь на остановке' : holdText(command.seconds)
  else if (demo || vehicle?.next_stop_id) instruction = 'Следуйте по маршруту'
  else if (vehicle?.trip_id) instruction = 'Конечная остановка'
  else if (snapshot) instruction = 'Ожидайте начала рейса'
  const nextStop = demo ? stopName(demoHold.stop_id) : vehicle?.next_stop_id ? stopName(vehicle.next_stop_id) : '—'
  const activeCommand = Boolean(command && command.id === opened?.id && !stale && !terminal)
  const canConfirm = activeCommand && atCommandStop && !isConfirmed

  function confirm() {
    if (!opened || !canConfirm) return
    const next = [...confirmed, opened.id]
    setConfirmed(next)
    try { sessionStorage.setItem('akzhar-driver-confirmed', JSON.stringify(next)) } catch { /* In-memory confirmation is available. */ }
    setOpened(null)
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
        <dd>{!demo && vehicles.length > 1 ? <select id="driver-bus" value={vehicle?.vehicle_id} onChange={(event) => setBusId(event.target.value)}>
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
        <Interval label="Целевой" seconds={demo ? 240 : snapshot?.target_headway_seconds} />
        <Interval label="Текущий" seconds={demo ? 180 : current === null ? null : current * 60} />
      </dl>
      <p>{stale ? 'Последний полученный снимок' : demo ? 'Пример замера на остановке' : latest ? `Замер · ${stopName(latest.stop_id)}` : 'Замер на остановке ещё недоступен'}</p>
    </section>
    <section className="driver-inbox" aria-labelledby="driver-inbox-title">
      <div><h2 id="driver-inbox-title">Команда диспетчера</h2>
        <p role="status">{isConfirmed ? 'Получение подтверждено' : command && !stale ? 'Откройте на остановке' : 'Нет новой команды'}</p>
      </div>
      {command && !isConfirmed && !stale && <button className="driver-secondary" type="button" onClick={() => setOpened(command)}>Открыть</button>}
    </section>
    {demo && <p className="driver-demo-note">Для данных симуляции откройте прогон в режиме «Диспетчер» и вернитесь сюда.</p>}
    {opened && <CommandDialog command={opened} stop={stopName(opened.stop_id)} active={activeCommand}
      canConfirm={canConfirm} demo={demo} onStop={() => setDemoStopped(true)} onConfirm={confirm} onClose={() => setOpened(null)} />}
  </main>
}
