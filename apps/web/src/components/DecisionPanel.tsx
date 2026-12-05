import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { ApiClient, ApiClientError } from '../api/client'
import type { Alert, DataValue, Decision, DecisionCreate, Network, Recommendation, RunEvent, Snapshot } from '../api/types'
import { numeric } from '../data/analysis'
import {
  actionLabels, choiceLabels, createDecisionSubmitter, decisionFailure, decisionHistory, decisionTime,
  executionLabels, linkedEvidence, problemLabels, readDecisionJournal, recommendationStatus, type DecisionsApi,
} from '../data/decisions'

const statusLabels = { available: 'Доступно', unavailable: 'Недоступно', expired: 'Срок истёк', decided: 'Решение зафиксировано' }
const severityLabels = { info: 'Информация', warning: 'Внимание', critical: 'Критично' }
const confidenceLabels = { high: 'высокая', medium: 'средняя', low: 'низкая', insufficient_data: 'недостаточно данных' }
const sources: Record<string, string> = { door_counters: 'Счётчики дверей', derived_from_counters: 'Расчёт по счётчикам дверей' }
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

function Evidence({ ids, snapshot, network, alert }: { ids: string[]; snapshot?: Snapshot; network?: Network; alert?: Alert }) {
  const linked = snapshot ? linkedEvidence(ids, snapshot) : undefined
  const stops = new Map(network?.stops.map(({ id, name }) => [id, name]))
  const kind = alert?.kind
  return <details className="decision-evidence">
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
        <strong>Автобус {bus.vehicle_id} · вместимость {bus.capacity} пасс.</strong>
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
  return <article className="decision-option" aria-label={actionLabels[item.kind]}>
    <header><h5>{actionLabels[item.kind]}</h5><span className="decision-status" data-status={status}>{statusLabels[status]}</span></header>
    <p>{item.reason}</p>
    {status === 'unavailable' && <p className="decision-warning">{item.unavailable_reason || 'Сервер не указал причину недоступности.'}</p>}
    {status === 'expired' && <p className="decision-warning">Срок рекомендации истёк. Обновите варианты.</p>}
    {hold && <p>HOLD помогает выровнять интервалы и увеличивает время в пути для пассажиров в салоне. Число мест остаётся прежним.</p>}
    <h6>Прогноз</h6>
    {(hold || forecast?.headway_minutes || forecast?.in_vehicle_delay_minutes || forecast?.load_ratio || forecast?.capacity_risk)
      ? <dl>
        {(hold || forecast?.headway_minutes) && <Metric label={hold ? 'Интервал после HOLD' : 'Интервал'} value={forecast?.headway_minutes} />}
        {(hold || forecast?.in_vehicle_delay_minutes) && <Metric label="Задержка пассажиров в салоне" value={forecast?.in_vehicle_delay_minutes} />}
        {forecast?.load_ratio && <Metric label="Доля занятых мест" value={forecast.load_ratio} />}
        {forecast?.capacity_risk && <Metric label="Риск нехватки вместимости" value={forecast.capacity_risk} />}
      </dl> : <p>Сервер не предоставил прогноз.</p>}
    {item.kind === 'PLAN_FEEDER' && <p>Предложение для анализа. Принятие фиксирует решение по плану.</p>}
    <h6>Ограничения</h6>
    {item.constraints.length ? <ul>{item.constraints.map((constraint, index) => <li key={index}>{constraint}</li>)}</ul>
      : <p>Сервер не указал дополнительных ограничений.</p>}
    <small>Действует до {decisionTime(item.expires_at)} по времени сценария · расчёт {item.calculation_version}</small>
    <div className="decision-actions">
      <button type="button" className="button primary" disabled={disabled || status !== 'available'} onClick={(event) => confirm(item, 'accept', event.currentTarget)}>Принять</button>
      <button type="button" className="button secondary" disabled={disabled || status !== 'available'} onClick={(event) => confirm(item, 'reject', event.currentTarget)}>Отклонить</button>
    </div>
  </article>
}

export function DecisionOptions({ items, snapshot, network, statusOf, disabled, confirm }: {
  items: Recommendation[]; snapshot?: Snapshot; network?: Network; statusOf: StatusOf; disabled: boolean; confirm: OptionProps['confirm']
}) {
  const alerts = snapshot?.alerts ?? []
  const linked = new Set<string>()
  const renderOption = (item: Recommendation) => <Option key={item.id} item={item} status={statusOf(item)} disabled={disabled} confirm={confirm} />

  return <>
    {alerts.map((alert) => {
      const options = items.filter((item) => item.evidence_ids.includes(alert.id))
      options.forEach((item) => linked.add(item.id))
      return <section className="decision-problem" data-kind={alert.kind} key={alert.id}>
        <header><h4>{problemLabels[alert.kind]}</h4><span>{severityLabels[alert.severity]}</span></header>
        <p>{alert.message}</p>
        <Evidence ids={[alert.id, ...options.flatMap((item) => item.evidence_ids)]} snapshot={snapshot} network={network} alert={alert} />
        <h5>Варианты</h5>
        {options.length ? options.map(renderOption) : <p>Для этой проблемы сервер не предложил вариантов.</p>}
      </section>
    })}
    {items.some((item) => !linked.has(item.id)) && <section className="decision-problem">
      <header><h4>Варианты без привязки к проблеме</h4></header>
      {items.filter((item) => !linked.has(item.id)).map((item) => <div key={item.id} className="decision-unlinked">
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
  snapshot: PromiseSettledResult<Snapshot>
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

function DecisionRun({ api, runId, network, online }: { api: DecisionsApi; runId: string; network?: Network; online: boolean }) {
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
    Promise.allSettled([api.recommendations(runId), api.snapshot(runId), readDecisionJournal(api, runId)])
      .then(([recommendations, snapshot, journal]) => {
        if (active) setRequests({ revision, recommendations, snapshot, journal })
      })
    return () => { active = false }
  }, [api, online, runId, revision])

  const loading = online && requests?.revision !== revision
  const snapshot = requests?.snapshot.status === 'fulfilled' ? requests.snapshot.value : undefined
  const items = requests?.recommendations.status === 'fulfilled' ? requests.recommendations.value.items : []
  const events = requests?.journal.status === 'fulfilled' ? requests.journal.value : []
  const history = decisionHistory(events, receipts)
  const labels = new Map(items.map((item) => [item.id, actionLabels[item.kind]]))
  const statusOf: StatusOf = (item) => {
    if (history.some((entry) => entry.recommendation_id === item.id)) return 'decided'
    if (expired.includes(item.id)) return 'expired'
    return recommendationStatus(item, snapshot)
  }
  const disabled = !online || loading || busy
  const selected = intent && items.find((item) => item.id === intent.item.id)
  const canSubmit = Boolean(selected && statusOf(selected) === 'available')

  function confirm(item: Recommendation, choice: Intent['choice'], trigger: HTMLButtonElement) {
    if (disabled || statusOf(item) !== 'available') return
    focus.capture(trigger)
    setDialogError(undefined)
    setFeedback(undefined)
    setIntent({ item, choice })
  }

  async function submit() {
    if (!intent || !selected || disabled || !canSubmit) return
    const request = submitDecision(runId, selected, intent.choice, snapshot)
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
    <div className="decision-toolbar">
      <p>Прогон · <strong>{runId}</strong>{snapshot && <small>Снимок на {decisionTime(snapshot.simulation_time)} · Бишкек</small>}</p>
      <button type="button" className="button secondary" disabled={disabled} onClick={refresh}>Обновить</button>
    </div>
    {!online && <p role="alert">Соединение потеряно. Отправка решений приостановлена.</p>}
    {loading && <p role="status">Обновляем рекомендации, снимок и журнал…</p>}
    {feedback && <p className="decision-feedback" role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
    <h3 id="decision-problems" tabIndex={-1}>Проблемы и варианты</h3>
    {requests?.recommendations.status === 'rejected' && <p role="alert">{loadError(requests.recommendations.reason,
      'Сервер пока не предоставляет рекомендации.', 'Не удалось загрузить рекомендации.')}</p>}
    {requests?.snapshot.status === 'rejected' && <p role="alert">{loadError(requests.snapshot.reason,
      'Сервер пока не предоставляет снимки прогона.', 'Не удалось загрузить доказательства из снимка.')}</p>}
    {requests?.recommendations.status === 'fulfilled' && !items.length && <p>Актуальных рекомендаций нет.</p>}
    <DecisionOptions items={items} snapshot={snapshot} network={network} statusOf={statusOf} disabled={disabled} confirm={confirm} />
    <section className="decision-journal" aria-labelledby="decision-journal-title">
      <h3 id="decision-journal-title">История решений и исполнения</h3>
      {requests?.journal.status === 'rejected' && <p role="alert">{loadError(requests.journal.reason,
        'Сервер пока не предоставляет журнал.', 'Не удалось загрузить журнал.')}</p>}
      {requests?.journal.status === 'fulfilled' && !history.length && <p>В журнале пока нет решений.</p>}
      {history.length > 0 && <ol>{history.map((entry) => <li key={entry.id}>
        <strong>{labels.get(entry.recommendation_id) ?? `Рекомендация ${entry.recommendation_id}`}</strong>
        <div>{choiceLabels[entry.choice]} · {executionLabels[entry.execution_status]}</div>
        <small>{decisionTime(entry.decided_at)} · {entry.actor === 'dispatcher' ? 'Диспетчер' : entry.actor}</small>
        {entry.reason && <div>{entry.reason}</div>}
      </li>)}</ol>}
    </section>
    {intent && <Confirmation intent={intent} busy={busy} canSubmit={!disabled && canSubmit}
      error={dialogError ?? (!online ? 'Соединение потеряно.' : !loading && !canSubmit ? 'Этот вариант больше недоступен.' : undefined)}
      cancel={() => setIntent(undefined)} submit={submit} restoreFocus={focus.restore} />}
  </div>
}

type Demo = { api: DecisionsApi; runId: string }

export function DecisionPanel({ demo, network, online }: { demo: boolean; network?: Network; online: boolean }) {
  const client = useMemo(() => new ApiClient(import.meta.env.VITE_API_URL || '/api/v1'), [])
  const [runId, setRunId] = useState(() => new URLSearchParams(window.location.search).get('run_id')?.trim() ?? '')
  const [draft, setDraft] = useState(runId)
  const [fixture, setFixture] = useState<Demo>()
  const [fixtureError, setFixtureError] = useState(false)
  const [runSelection, setRunSelection] = useState(0)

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

  function selectRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const id = draft.trim()
    if (!id || id === runId) return
    setRunId(id)
    setRunSelection((value) => value + 1)
    const url = new URL(window.location.href)
    url.searchParams.set('run_id', id)
    window.history.replaceState(null, '', url)
  }

  const source = runId ? { runId, api: client } : fixture
  return <aside className="recommendation-card" aria-labelledby="recommendation-title">
    <header className="card-heading"><div><h2 id="recommendation-title">Решения диспетчера</h2>
      <p>{!runId && demo ? 'Учебный прогон · данные для разработки' : 'Рекомендации и журнал прогона'}</p>
    </div></header>
    <form className="decision-run-form" onSubmit={selectRun}>
      <label>Идентификатор прогона<input value={draft} onChange={(event) => setDraft(event.target.value)} required /></label>
      <button type="submit" className="button secondary" disabled={!online || !draft.trim() || draft.trim() === runId}>Открыть</button>
    </form>
    {source ? <DecisionRun key={runSelection} {...source} online={online} network={runId && demo ? undefined : network} />
      : <div className="decisions-body" role={fixtureError ? 'alert' : 'status'}>
        {fixtureError ? 'Не удалось загрузить учебный прогон.' : demo ? 'Загружаем учебный прогон…' : 'Укажите идентификатор прогона, чтобы получить рекомендации.'}
      </div>}
  </aside>
}
