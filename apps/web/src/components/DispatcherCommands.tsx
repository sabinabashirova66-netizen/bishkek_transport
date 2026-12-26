import { useRef, useState } from 'react'
import { vehicleName } from '../data/vehicles'
import type { ApiClient } from '../api/client'
import type { DriverCommandCreate, Snapshot, VehicleState } from '../api/types'

export function DispatcherCommands({ api, snapshot, vehicle, selectVehicle, stopName, lineName, online, refresh, canSend, allowAssignment }: {
  api: ApiClient; snapshot: Snapshot; vehicle?: VehicleState; selectVehicle: (id: string) => void
  stopName: (id: string) => string; lineName: (id: string) => string; online: boolean; refresh: () => void; canSend: boolean; allowAssignment: boolean
}) {
  const sending = useRef(false)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>()
  const availability = snapshot.command_availability?.find((item) => item.vehicle_id === vehicle?.vehicle_id)
  const holdStop = availability?.hold_stop_id
  const transferStop = snapshot.transfer_stop_id
  const target = snapshot.transfer_destination_route_id
  const vehicleId = vehicle?.vehicle_id
  const origin = vehicle?.origin_route_id
  const selected = vehicle?.trip_id && online && !busy
  const sharedBlock = availability?.hold_reason && availability.hold_reason === availability.transfer_reason
    ? availability.hold_reason : undefined
  const noBus = 'Выберите автобус с действующим рейсом.'
  const holdReason = availability?.hold_reason ?? (!holdStop ? noBus : null)
  const transferReason = !transferStop ? 'В сценарии нет согласованной точки перехода.'
    : availability?.transfer_reason ?? (!vehicle?.trip_id ? noBus : null)
  const returnReason = sharedBlock ?? (!transferStop ? 'В сценарии нет согласованной точки перехода.'
    : availability?.return_reason ?? (!vehicle?.trip_id ? noBus : null))

  async function assign() {
    if (!vehicleId || !online || sending.current) return
    sending.current = true
    setBusy(true)
    try {
      await api.assignDriver(vehicleId, snapshot.run_id)
      setFeedback({ message: `Прогон назначен водителю · ${vehicleName(vehicleId)}` })
    } catch (failure) {
      setFeedback({ error: true, message: failure instanceof Error ? failure.message : 'Не удалось назначить прогон.' })
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  async function send(kind: DriverCommandCreate['kind'], stop: string | null | undefined) {
    if (!canSend || sending.current || !online || !vehicle?.trip_id || !stop) return
    sending.current = true
    setBusy(true)
    setFeedback(undefined)
    try {
      await api.sendCommand(snapshot.run_id, { kind, stop_id: stop, vehicle_id: vehicle.vehicle_id, trip_id: vehicle.trip_id })
      setFeedback({ message: `${vehicleName(vehicle.vehicle_id)} · команда отправлена` })
    } catch (error) {
      setFeedback({ error: true, message: error instanceof Error ? error.message : 'Не удалось отправить команду.' })
    } finally {
      refresh()
      setBusy(false)
      sending.current = false
    }
  }

  return <section className="selected-line dispatcher-commands" aria-labelledby="dispatcher-commands-title">
    <h2 id="dispatcher-commands-title">{canSend ? 'Команды водителю' : 'Назначение водителя'}</h2>
    <label>Автобус
      <select aria-label="Автобус" value={vehicleId ?? ''} onChange={(event) => { selectVehicle(event.target.value); setFeedback(undefined) }}>
        <option value="">Выберите автобус</option>
        {snapshot.vehicles.map((bus) => <option key={bus.vehicle_id} value={bus.vehicle_id}>
          {vehicleName(bus.vehicle_id)}{bus.route_id && ` · ${lineName(bus.route_id)}`}{bus.trip_id ? '' : ' · вне рейса'}
        </option>)}
      </select>
    </label>
    {allowAssignment && (vehicleId === 'bus-01' || vehicleId === 'bus-02') && <button type="button"
      className="button secondary" disabled={busy || !online} onClick={() => void assign()}>Назначить прогон</button>}
    {canSend && sharedBlock && <p id="shared-command-detail">{sharedBlock}</p>}
    {canSend && <div className="decision-actions">
      <div>
        {!sharedBlock && <p id="hold-command-detail">{holdReason ?? (holdStop && stopName(holdStop))}</p>}
        <button type="button" className="button primary" aria-describedby={sharedBlock ? 'shared-command-detail' : 'hold-command-detail'}
          disabled={!selected || !holdStop} onClick={() => void send('HOLD', holdStop)}>Удержать на 60 с</button>
      </div>
      <div>
        {!transferReason && transferStop && target && <p>{stopName(transferStop)} → линия {lineName(target)}</p>}
        {transferReason && !sharedBlock && <p id="transfer-command-detail">{transferReason}</p>}
        <button type="button" className="button secondary" aria-describedby={sharedBlock ? 'shared-command-detail' : transferReason ? 'transfer-command-detail' : undefined}
          disabled={!selected || Boolean(transferReason)} onClick={() => void send('TRANSFER', transferStop)}>Отправить перевод</button>
      </div>
      {origin && <div>
        <p id="return-command-detail">{returnReason ?? (transferStop && `${stopName(transferStop)} → линия ${lineName(origin)}`)}</p>
        <button type="button" className="button secondary" aria-describedby="return-command-detail"
          disabled={!selected || Boolean(returnReason)} onClick={() => void send('RETURN_TRANSFER', transferStop)}>Вернуть на исходную линию</button>
      </div>}
    </div>}
    {feedback && <p role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
  </section>
}
