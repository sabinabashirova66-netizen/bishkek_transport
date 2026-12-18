import { vehicleName } from '../data/vehicles'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { Decision, Recommendation, RunEvent } from '../api/types'
import { actionLabels, choiceLabels, decisionTime, executionLabels, readDecisionJournal } from '../data/decisions'

export function ExperimentJournal({ api, runId, policyLabel }: {
  api: ApiClient
  runId: string
  policyLabel: string
}) {
  const [events, setEvents] = useState<RunEvent[]>()
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const lifetime = new AbortController()
    readDecisionJournal(api, runId, 0, 500, lifetime.signal).then((journal) => {
      if (!lifetime.signal.aborted) setEvents(journal)
    }).catch((failure: unknown) => {
      if (!lifetime.signal.aborted) setError(failure instanceof Error ? failure.message : 'Не удалось загрузить журнал.')
    })
    return () => lifetime.abort()
  }, [api, runId, refresh])

  const executions = new Map(events?.filter((event) => event.kind === 'DECISION_EXECUTION')
    .map((event) => [event.payload.decision_id, event]))
  const decisions = events?.filter((event) => event.kind === 'DECISION_RECORDED')
  return <details className="experiment-journal" open>
    <summary>Журнал действий · {policyLabel}</summary>
    {error && <p role="alert">{error} <button type="button" className="button secondary" onClick={() => {
      setError('')
      setRefresh((value) => value + 1)
    }}>Повторить загрузку</button></p>}
    {!error && !decisions && <p role="status">Загружаем журнал…</p>}
    {decisions?.length === 0 && <p>В журнале нет вмешательств.</p>}
    {!!decisions?.length && <ul>{decisions.map(({ payload, sequence, occurred_at }) => {
      const execution = executions.get(payload.decision_id)
      const status = (execution?.payload.execution_status ?? payload.execution_status) as Decision['execution_status']
      const kind = payload.kind as Recommendation['kind']
      return <li key={sequence}>
        <strong>{actionLabels[kind] ?? String(kind)}</strong> · {choiceLabels[payload.choice as Decision['choice']]} · {executionLabels[status]}
        {' · '}{decisionTime(execution?.occurred_at ?? occurred_at)}
        {typeof payload.vehicle_id === 'string' && ` · ${vehicleName(payload.vehicle_id)}`}
        {typeof payload.seconds === 'number' && payload.seconds > 0 && ` · ${payload.seconds} с`}
        {typeof payload.reason === 'string' && <p>{payload.reason}</p>}
      </li>
    })}</ul>}
  </details>
}
