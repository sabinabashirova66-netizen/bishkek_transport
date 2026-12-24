import { vehicleName } from '../data/vehicles'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiClientError } from '../api/client'
import type { Alert, DataValue, Decision, DecisionCreate, Network, Recommendation, RunEvent, Snapshot } from '../api/types'
import { numeric } from '../data/analysis'
import {
  actionLabels, choiceLabels, createDecisionSubmitter, decisionFailure, decisionHistory, decisionTime,
  driverCommandLabels, executionLabels, linkedEvidence, problemLabels, readDecisionJournal, recommendationStatus, type DecisionsApi,
} from '../data/decisions'

const statusLabels = { available: 'Доступно', unavailable: 'Недоступно', expired: 'Срок истёк', decided: 'Решение зафиксировано' }
const severityLabels = { info: 'Информация', warning: 'Внимание', critical: 'Критично' }
const confidenceLabels = { high: 'высокая', medium: 'средняя', low: 'низкая', insufficient_data: 'недостаточно данных' }
const sources: Record<string, string> = {
  door_counters: 'Счётчики дверей', derived_from_counters: 'Расчёт по счётчикам дверей',
  multiline_headway: 'Расчёт по времени оборота и выпуску автобусов',
}
const units: Record<string, string> = { minutes: 'мин', passengers: 'пасс.', ratio: 'доля', '%': '%', percent: '%' }
const formatNumber = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })

function Metric({ label, value }: { label: string; value?: DataValue | null }) {
  const amount = value ? numeric(value) : null
  const unit = value ? units[value.unit] ?? value.unit : ''
  return <div className="decision-metric">
    <dt>{label}</dt>
    <dd>{amount === null ? 'Нет данных' : <><strong>{formatNumber.format(amount)} {unit}</strong>
      <small>{value?.status === 'estimated' ? 'Оценка' : 'Измерено'} · уверенность {value && confidenceLabels[value.confidence]}</small>
      {value?.source && <small>Источник · {sources[value.source] ?? value.source}</small>}
      {value?.observed_at && <small>Наблюдение · {decisionTime(value.observed_at)}</small>}
      {value && !value.censored && (value.lower != null || value.upper != null) && <small>
        Границы · {value.lower == null ? '—' : formatNumber.format(value.lower)} … {value.upper == null ? '—' : formatNumber.format(value.upper)} {unit}
      </small>}
    </>}</dd>
  </div>
}

function Evidence({ ids, snapshot, network, alert, expanded }: { expanded?: boolean; ids: string[]; snapshot?: Snapshot; network?: Network; alert?: Alert }) {
  const linked = snapshot ? linkedEvidence(ids, snapshot) : undefined
  const stops = new Map(network?.stops.map(({ id, name }) => [id, name]))
  const kind = alert?.kind
  return <details className="decision-evidence" open={expanded}>
    <summary>Доказательства</summary>
    {!linked && <p>Снимок недоступен. Проверьте состояние загрузки.</p>}
    {linked && <>
      {linked.alerts.filter((entry) => entry.id !== alert?.id).map((entry) => <p key={entry.id}>{entry.message}</p>)}
      {linked.measurements.map((row, index) => <div key={index} className="evidence-row">
        <strong>{stops.get(row.stop_id) ?? row.stop_id} · {row.trip_id}</strong>
        <small>Прибытие · {decisionTime(row.arrival_at)}</small>
        <dl>
          {kind !== 'CAPACITY_RISK' && <Metric label="Интервал прибытия" value={row.headway_minutes} />}
          {kind !== 'HEADWAY_IRREGULARITY' && <Metric label="Загрузка после остановки" value={row.load_after} />}
        </dl>
        {kind !== 'HEADWAY_IRREGULARITY' && row.boardings.censored && <p>Места закончились, точное число ожидающих неизвестно.</p>}
      </div>)}
      {kind !== 'HEADWAY_IRREGULARITY' && linked.vehicles.map((bus) => <div key={bus.vehicle_id} className="evidence-row">
        <strong>{vehicleName(bus.vehicle_id)} · вместимость {bus.capacity} пасс.</strong>
        {numeric(bus.load) !== null && <dl><Metric label="Загрузка в снимке" value={bus.load} /></dl>}
      </div>)}
      {linked.unresolved.length > 0 && <p>Нет записей в снимке для ссылок {linked.unresolved.join(', ')}.</p>}
      {!ids.length && <p>Сервер не приложил ссылки на наблюдения.</p>}
    </>}
  </details>
}

type StatusOf = (item: Recommendation) => Recommendation['status']
type OptionProps = { item: Recommendation; status: Recommendation['status']; disabled: boolean; confirm: (item: Recommendation, choice: DecisionCreate['choice'], trigger: HTMLButtonElement) => void }

function Option({ item, status, disabled, confirm }: OptionProps) {
  const forecast = item.forecast
  const hold = item.kind === 'HOLD'
  const transfer = item.kind === 'TRANSFER'
  const headway = forecast?.destination_headway_minutes ?? forecast?.headway_minutes
  return <article className="decision-option" aria-label={actionLabels[item.kind]} data-recommendation-id={item.id}>
    <header><h5>{actionLabels[item.kind]}</h5><span className="decision-status" data-status={status}>{statusLabels[status]}</span></header>
    <p>{item.reason}</p>
    {status === 'unavailable' && <p className="decision-warning">{item.unavailable_reason || 'Сервер не указал причину недоступности.'}</p>}
    {status === 'expired' && <p className="decision-warning">Срок рекомендации истёк. Обновите варианты.</p>}
    <details className="option-details"><summary>Прогноз и ограничения</summary>
    {hold && <p>Удержание на остановке помогает выровнять интервалы и увеличивает время в пути для пассажиров в салоне. Число мест остаётся прежним.</p>}
    <h6>Прогноз</h6>
    {(hold || headway || forecast?.source_headway_minutes || forecast?.in_vehicle_delay_minutes || forecast?.load_ratio || forecast?.capacity_risk)
      ? <dl>
        {forecast?.source_headway_minutes && <Metric label="Интервал исходной линии" value={forecast.source_headway_minutes} />}
        {(hold || headway) && <Metric label={hold ? 'Интервал после удержания' : transfer ? 'Интервал принимающей линии' : 'Интервал'} value={headway} />}
        {(hold || forecast?.in_vehicle_delay_minutes) && <Metric label="Задержка пассажиров в салоне" value={forecast?.in_vehicle_delay_minutes} />}
        {forecast?.load_ratio && <Metric label="Доля занятых мест" value={forecast.load_ratio} />}
        {forecast?.capacity_risk && <Metric label="Риск нехватки вместимости" value={forecast.capacity_risk} />}
      </dl> : <p>Сервер не предоставил прогноз.</p>}
    {item.kind === 'PLAN_FEEDER' && <p>Предложение для анализа. Принятие фиксирует решение по плану.</p>}
    <h6>Ограничения</h6>
    {item.constraints.length ? <ul>{item.constraints.map((constraint, index) => <li key={index}>{constraint}</li>)}</ul>
      : <p>Сервер не указал дополнительных ограничений.</p>}
    <small>Действует до {decisionTime(item.expires_at)} по времени сценария · расчёт {item.calculation_version}</small>
    </details>
    <div className="decision-actions">
      <button type="button" className="button primary" disabled={disabled || status !== 'available'} onClick={(event) => confirm(item, 'accept', event.currentTarget)}>Принять</button>
      <button type="button" className="button secondary" disabled={disabled || status !== 'available'} onClick={(event) => confirm(item, 'reject', event.currentTarget)}>Отклонить</button>
    </div>
  </article>
}

export function DecisionOptions({ items, snapshot, network, statusOf, disabled, confirm, selectedAlertId, onlyLinkedAlerts = false }: {
  selectedAlertId?: string; onlyLinkedAlerts?: boolean; items: Recommendation[]; snapshot?: Snapshot; network?: Network; statusOf: StatusOf; disabled: boolean; confirm: OptionProps['confirm']
}) {
  const alerts = snapshot?.alerts ?? []
  const optionsByAlert = new Map<string, Recommendation[]>()
  const unlinked: Recommendation[] = []
  for (const item of items) {
    const direct = alerts.find((alert) => item.evidence_ids.includes(alert.id))
    const capacityAlerts = item.kind === 'DISPATCH_RESERVE' || item.kind === 'SHORT_TURN' || item.kind === 'TRANSFER'
      ? alerts.filter((alert) => alert.kind === 'CAPACITY_RISK' && alert.evidence_ids.some((id) => item.evidence_ids.includes(id)))
      : []
    const alert = direct ?? capacityAlerts.find((entry) => entry.id === selectedAlertId) ?? capacityAlerts[0]
    if (alert) optionsByAlert.set(alert.id, [...(optionsByAlert.get(alert.id) ?? []), item])
    else unlinked.push(item)
  }
  const renderOption = (item: Recommendation) => <Option key={item.id} item={item} status={statusOf(item)} disabled={disabled} confirm={confirm} />

  return <>
    {alerts.filter((alert) => !onlyLinkedAlerts || optionsByAlert.has(alert.id)).map((alert) => {
      const options = optionsByAlert.get(alert.id) ?? []
      return <section className="decision-problem" data-kind={alert.kind} key={alert.id}
        id={`line-alert-${alert.id}`} tabIndex={-1} data-selected={selectedAlertId === alert.id}>
        <header><h4>{problemLabels[alert.kind]}</h4><span>{severityLabels[alert.severity]}</span></header>
        <p>{alert.message}</p>
        <Evidence ids={[alert.id]} snapshot={snapshot} network={network} alert={alert} expanded={selectedAlertId === alert.id ? true : undefined} />
        <h5>Варианты</h5>
        {options.length ? options.map(renderOption) : <p>Для этой проблемы сервер не предложил вариантов.</p>}
      </section>
    })}
    {unlinked.length > 0 && <section className="decision-problem">
      <header><h4>Варианты без привязки к проблеме</h4></header>
      {unlinked.map((item) => <div key={item.id} className="decision-unlinked">
        <Evidence ids={item.evidence_ids} snapshot={snapshot} network={network} />
        {renderOption(item)}
      </div>)}
    </section>}
  </>
}

type Intent = { item: Recommendation; choice: DecisionCreate['choice'] }

function Confirmation({ intent, busy, canSubmit, error, cancel, submit, restoreFocus }: {
  intent: Intent; busy: boolean; canSubmit: boolean; error?: string; cancel: () => void; submit: () => void; restoreFocus: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const cancelButton = useRef<HTMLButtonElement>(null)
  const errorMessage = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    const element = dialog.current
    if (!element) return
    element.showModal()
    cancelButton.current?.focus()
    return () => {
      element.close()
      restoreFocus()
    }
  }, [restoreFocus])
  useEffect(() => { if (error) errorMessage.current?.focus() }, [error])
  const accepting = intent.choice === 'accept'

  return <dialog ref={dialog} className="decision-dialog" aria-labelledby="confirm-title" aria-describedby="confirm-message"
    onCancel={(event) => { event.preventDefault(); if (!busy) cancel() }}>
    <h3 id="confirm-title">{accepting ? 'Принять рекомендацию?' : 'Отклонить рекомендацию?'}</h3>
    <p id="confirm-message">{actionLabels[intent.item.kind]}</p>
    {busy && <p role="status">Отправляем решение…</p>}
    {error && <p ref={errorMessage} tabIndex={-1} role="alert">{error}</p>}
    <div className="decision-actions">
      <button ref={cancelButton} type="button" className="button secondary" disabled={busy} onClick={cancel}>Отмена</button>
      <button type="button" className="button primary" disabled={!canSubmit} onClick={submit}>
        {error ? 'Повторить отправку' : 'Подтвердить'}
      </button>
    </div>
  </dialog>
}

type Requests = {
  revision: number
  recommendations: PromiseSettledResult<{ items: Recommendation[] }>
  journal: PromiseSettledResult<RunEvent[]>
}

function loadError(error: unknown, unavailable: string, fallback: string) {
  if (error instanceof ApiClientError) {
    if (error.status === 501) return unavailable
    if (error.status === 0) return 'Нет связи с сервером. Повторите обновление.'
    if (error.status === 404) return 'Прогон не найден. Проверьте идентификатор.'
  }
  return fallback
}

function DecisionRun({ api, runId, network, online, sharedSnapshot, demo, selectedAlertId }: {
  selectedAlertId?: string; api: DecisionsApi; runId: string; network?: Network; online: boolean; sharedSnapshot?: Snapshot; demo: boolean
}) {
  const [demoSnapshot, setDemoSnapshot] = useState<Snapshot>()
  const snapshot = demo ? demoSnapshot : sharedSnapshot
  const journal = useRef<RunEvent[]>([])
  const journalCursor = useRef(0)
  const refreshQueued = useRef(false)
  const [revision, setRevision] = useState(0)
  const [requests, setRequests] = useState<Requests>()
  const [receipts, setReceipts] = useState<Decision[]>([])
  const [expired, setExpired] = useState<string[]>([])
  const [intent, setIntent] = useState<Intent>()
  const [busy, setBusy] = useState(false)
  const [dialogError, setDialogError] = useState<string>()
  const [feedback, setFeedback] = useState<{ error: boolean; message: string }>()
  const submitDecision = useMemo(() => createDecisionSubmitter(api), [api])
  const focus = useMemo(() => {
    let trigger: HTMLElement | undefined
    return {
      capture: (button: HTMLButtonElement) => { trigger = button },
      restore: () => {
        if (trigger?.isConnected && !trigger.matches(':disabled')) trigger.focus()
        else document.getElementById('decision-problems')?.focus()
      },
    }
  }, [])
  const refresh = () => setRevision((value) => value + 1)

  useEffect(() => {
    if (!online) return
    let active = true
    let loading = false
    const sync = async () => {
      if (!active || loading) return
      loading = true
      refreshQueued.current = false
      const [recommendations, history, fixture] = await Promise.allSettled([
        api.recommendations(runId),
        readDecisionJournal(api, runId, journalCursor.current),
        demo ? api.snapshot(runId) : undefined,
      ])
      loading = false
      if (!active) return
      if (history.status === 'fulfilled') {
        journal.current = [...journal.current, ...history.value]
        for (const event of history.value) journalCursor.current = Math.max(journalCursor.current, event.sequence)
      }
      if (fixture.status === 'fulfilled' && fixture.value) setDemoSnapshot(fixture.value)
      setRequests({ revision, recommendations, journal: history.status === 'rejected' && !journal.current.length
        ? history : { status: 'fulfilled', value: journal.current } })
    }
    void sync()
    const timer = window.setInterval(() => { if (refreshQueued.current) void sync() }, 500)
    return () => { active = false; window.clearInterval(timer) }
  }, [api, demo, online, runId, revision])

  useEffect(() => { refreshQueued.current = true }, [sharedSnapshot])

  const loading = online && requests?.revision !== revision
  const items = requests?.recommendations.status === 'fulfilled' ? requests.recommendations.value.items : []
  const twoLines = Boolean(snapshot?.lines?.length)
  const visibleOptions = items.filter((item) => item.calculation_version !== 'dispatch-v1'
    && (!twoLines || item.kind === 'TRANSFER' || item.calculation_version === 'multiline-v1'))
  const events = requests?.journal.status === 'fulfilled' ? requests.journal.value : []
  const history = decisionHistory(events, receipts)
  const labels = new Map(items.map((item) => [item.id, actionLabels[item.kind]]))
  const statusOf: StatusOf = (item) => {
    if (history.some((entry) => entry.recommendation_id === item.id)) return 'decided'
    if (expired.includes(item.id)) return 'expired'
    return recommendationStatus(item, demo ? snapshot : undefined)
  }
  const disabled = !online || loading || busy
  const terminal = snapshot?.status === 'completed' || snapshot?.status === 'failed'
  const decisionDisabled = disabled || terminal
  const selected = intent && items.find((item) => item.id === intent.item.id)
  const canSubmit = Boolean(dialogError || selected && statusOf(selected) === 'available')

  function confirm(item: Recommendation, choice: Intent['choice'], trigger: HTMLButtonElement) {
    if (decisionDisabled || statusOf(item) !== 'available') return
    focus.capture(trigger)
    setDialogError(undefined)
    setFeedback(undefined)
    setIntent({ item, choice })
  }

  async function submit() {
    if (!intent || decisionDisabled || !canSubmit) return
    const request = submitDecision(runId, dialogError ? intent.item : selected ?? intent.item, intent.choice, demo && !dialogError ? snapshot : undefined)
    if (!request) return
    setBusy(true)
    setDialogError(undefined)
    try {
      const result = await request
      setReceipts((previous) => [...previous.filter((item) => item.id !== result.id), result])
      setFeedback({ error: false, message: `${choiceLabels[result.choice]}. ${executionLabels[result.execution_status]}.` })
      setIntent(undefined)
      refresh()
    } catch (error) {
      const failure = decisionFailure(error)
      if (failure.refresh) {
        if (failure.kind === 'expired') setExpired((previous) => [...previous, intent.item.id])
        setFeedback({ error: true, message: failure.message })
        setIntent(undefined)
        refresh()
      } else {
        setDialogError(failure.message)
      }
    } finally {
      setBusy(false)
    }
  }

  return <div className="decisions-body">
    {!online && <p role="alert">Соединение потеряно. Отправка решений приостановлена.</p>}
    {terminal && <p>Приём решений по этому прогону закрыт.</p>}
    {loading && <p role="status">Обновляем рекомендации и журнал…</p>}
    {feedback && <p className="decision-feedback" role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
    <section aria-labelledby="decision-problems">
      <h3 id="decision-problems" className="visually-hidden" tabIndex={-1}>Рекомендации по линии</h3>
      {requests?.recommendations.status === 'rejected' && <p role="alert">{loadError(requests.recommendations.reason,
        'Сервер пока не предоставляет рекомендации.', 'Не удалось загрузить рекомендации.')}</p>}
      {requests?.recommendations.status === 'fulfilled' && !visibleOptions.length && <p>Актуальных рекомендаций нет.</p>}
      <DecisionOptions items={visibleOptions} snapshot={snapshot} network={network} statusOf={statusOf}
        disabled={decisionDisabled} confirm={confirm} selectedAlertId={selectedAlertId} onlyLinkedAlerts={twoLines} />
    </section>
    <section className="decision-journal" aria-labelledby="decision-journal-title">
      <h3 id="decision-journal-title">История решений и исполнения</h3>
      {requests?.journal.status === 'rejected' && <p role="alert">{loadError(requests.journal.reason,
        'Сервер пока не предоставляет журнал.', 'Не удалось загрузить журнал.')}</p>}
      {requests?.journal.status === 'fulfilled' && !history.length && <p>В журнале пока нет решений.</p>}
      {history.length > 0 && <ol>{[...history].reverse().map((entry) => {
        const command = snapshot?.driver_commands?.find((item) => item.id === entry.id)
        const stop = network?.stops.find((item) => item.id === command?.stop_id)?.name ?? command?.stop_id
        const lineName = (id: string) => network?.routes.find((item) => item.id === id)?.name ?? id
        const received = entry.acknowledged_at ?? command?.acknowledged_at
        return <li key={entry.id} data-decision-id={entry.id}>
          <strong>{command ? driverCommandLabels[command.kind] : labels.get(entry.recommendation_id) ?? `Рекомендация ${entry.recommendation_id}`}</strong>
          {command && <div>{vehicleName(command.vehicle_id)} · {stop}
            {command.kind === 'HOLD' && ` · ${command.seconds} с`}
            {command.source_route_id && command.destination_route_id
              && ` · ${lineName(command.source_route_id)} → ${lineName(command.destination_route_id)}`}
          </div>}
          {command ? <>
            <div>Получение · {received ? `Подтверждено в ${decisionTime(received)}` : 'Ожидает подтверждения'}</div>
            <div>Исполнение · {executionLabels[entry.execution_status]}</div>
          </> : <div>{choiceLabels[entry.choice]} · {executionLabels[entry.execution_status]}</div>}
          <small>{decisionTime(entry.decided_at)} · {entry.actor === 'dispatcher' ? 'Диспетчер' : entry.actor}</small>
          {entry.reason && <div>{entry.reason}</div>}
        </li>
      })}</ol>}
    </section>
    {intent && <Confirmation intent={intent} busy={busy} canSubmit={!decisionDisabled && canSubmit}
      error={terminal ? 'Приём решений по этому прогону закрыт.' : dialogError ?? (!online ? 'Соединение потеряно.' : !loading && !canSubmit ? 'Этот вариант больше недоступен.' : undefined)}
      cancel={() => setIntent(undefined)} submit={submit} restoreFocus={focus.restore} />}
  </div>
}

type Demo = { api: DecisionsApi; runId: string }

export function DecisionPanel({ api, runId, snapshot, demo, network, online, selectedAlertId }: {
  selectedAlertId?: string; api: DecisionsApi; runId: string; snapshot?: Snapshot; demo: boolean; network?: Network; online: boolean
}) {
  const [fixture, setFixture] = useState<Demo>()
  const [fixtureError, setFixtureError] = useState(false)

  useEffect(() => {
    if (import.meta.env.DEV && demo && network) {
      let active = true
      import('../data/decisions-fixture')
        .then(({ fixtureDecisions, fixtureRunId }) => {
          if (active) setFixture({ api: fixtureDecisions(network), runId: fixtureRunId })
        })
        .catch(() => { if (active) setFixtureError(true) })
      return () => { active = false }
    }
  }, [demo, network])

  const source = runId ? { runId, api } : fixture
  return <aside className="recommendation-card" aria-labelledby="recommendation-title">
    <header className="card-heading"><h2 id="recommendation-title">{snapshot?.lines?.length ? 'Рекомендации и журнал команд' : 'Рекомендации'}</h2></header>
    {source ? <DecisionRun key={source.runId} {...source} online={online} network={network} sharedSnapshot={snapshot} demo={demo} selectedAlertId={selectedAlertId} />
      : <div className="decisions-body" role={fixtureError ? 'alert' : 'status'}>
        {fixtureError ? 'Не удалось загрузить учебный прогон.' : demo ? 'Загружаем учебный прогон…' : 'Откройте прогон, чтобы получить рекомендации.'}
      </div>}
  </aside>
}
