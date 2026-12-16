import { useRef, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { DriverCommandCreate, Snapshot, VehicleState } from '../api/types'

export function DispatcherCommands({ api, snapshot, vehicle, selectVehicle, stopName, lineName, online, refresh }: {
  api: ApiClient; snapshot: Snapshot; vehicle?: VehicleState; selectVehicle: (id: string) => void
  stopName: (id: string) => string; lineName: (id: string) => string; online: boolean; refresh: () => void
}) {
  const sending = useRef(false)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>()
  const availability = snapshot.command_availability?.find((item) => item.vehicle_id === vehicle?.vehicle_id)
  const holdStop = availability?.hold_stop_id
  const transferStop = snapshot.transfer_stop_id
  const target = snapshot.transfer_destination_route_id
  const vehicleId = vehicle?.vehicle_id
  const driverUrl = new URLSearchParams({ mode: 'driver', run_id: snapshot.run_id, vehicle_id: vehicleId ?? '' })
  const selected = vehicle?.trip_id && online && !busy
  const noBus = 'Выберите автобус с действующим рейсом.'
  const holdReason = availability?.hold_reason ?? (!holdStop ? noBus : null)
  const transferReason = !transferStop ? 'В сценарии нет согласованной точки перехода.'
    : availability?.transfer_reason ?? (!vehicle?.trip_id ? noBus : null)

  async function send(kind: DriverCommandCreate['kind'], stop: string | null | undefined) {
    if (sending.current || !online || !vehicle?.trip_id || !stop) return
    sending.current = true
    setBusy(true)
    setFeedback(undefined)
    try {
      await api.sendCommand(snapshot.run_id, { kind, stop_id: stop, vehicle_id: vehicle.vehicle_id, trip_id: vehicle.trip_id })
      setFeedback({ message: `Команда для ${vehicle.vehicle_id} отправлена. Статус доступен в журнале.` })
    } catch (error) {
      setFeedback({ error: true, message: error instanceof Error ? error.message : 'Не удалось отправить команду.' })
    } finally {
      refresh()
      setBusy(false)
      sending.current = false
    }
  }

  return <section className="selected-line dispatcher-commands" aria-labelledby="dispatcher-commands-title">
    <h2 id="dispatcher-commands-title">Команды водителю</h2>
    <label>Автобус
      <select aria-label="Автобус" value={vehicleId ?? ''} onChange={(event) => { selectVehicle(event.target.value); setFeedback(undefined) }}>
        <option value="">Выберите автобус</option>
        {snapshot.vehicles.map((bus) => <option key={bus.vehicle_id} value={bus.vehicle_id}>
          {bus.vehicle_id} · {lineName(bus.route_id ?? '')}{bus.trip_id ? '' : ' · вне рейса'}
        </option>)}
      </select>
    </label>
    {vehicleId && <a href={`?${driverUrl}`} target="_blank" rel="noopener">Открыть вкладку водителя · {vehicleId}</a>}
    <div className="decision-actions">
      <div>
        <p id="hold-command-detail">{holdReason ?? (holdStop && stopName(holdStop))}</p>
        <button type="button" className="button primary" aria-describedby="hold-command-detail"
          disabled={!selected || !holdStop} onClick={() => void send('HOLD', holdStop)}>Удержать на 60 с</button>
      </div>
      <div>
        {transferStop && target && <p>Завершить рейс до остановки «{stopName(transferStop)}» и начать рейс на линии {lineName(target)}.</p>}
        {transferReason && <p id="transfer-command-detail">{transferReason}</p>}
        <button type="button" className="button secondary" aria-describedby={transferReason ? 'transfer-command-detail' : undefined}
          disabled={!selected || Boolean(transferReason)} onClick={() => void send('TRANSFER', transferStop)}>Отправить перевод</button>
      </div>
    </div>
    {feedback && <p role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
  </section>
}
