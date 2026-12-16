import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiClientError, type ApiClient } from '../api/client'
import type { ExperimentGroup, Scenario } from '../api/types'
import { ComparisonResult, downloadComparison, policyLabels } from './Comparison'
import { ExperimentJournal } from './ExperimentJournal'
import { runStatuses } from './RunControls'

export function Experiment({ api, groupId, selectGroup, scenarios, online }: {
  api: ApiClient
  groupId: string
  selectGroup: (id: string) => void
  scenarios: Scenario[]
  online: boolean
}) {
  const [scenario, setScenario] = useState('')
  const [seed, setSeed] = useState('42')
  const [group, setGroup] = useState<ExperimentGroup>()
  const [busy, setBusy] = useState(false)
  const [operationError, setOperationError] = useState('')
  const [exportError, setExportError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const retry = useRef<{ inputs: string; key: string }>()
  const scenarioId = scenarios.find((item) => item.id === scenario)?.id ?? scenarios[0]?.id ?? ''
  const current = group?.id === groupId ? group : undefined
  const resumable = current?.status === 'created' || current?.status === 'running'

  useEffect(() => {
    if (!groupId || !online) return
    const lifetime = new AbortController()
    let timer: number | undefined

    async function read() {
      let delay = 1000
      try {
        const value = await api.experiment(groupId, lifetime.signal)
        if (lifetime.signal.aborted) return
        setGroup(value)
        setLoadError('')
        if (value.status === 'completed' || value.status === 'failed') return
      } catch (error) {
        if (lifetime.signal.aborted) return
        setLoadError(error instanceof Error ? error.message : 'Не удалось загрузить группу.')
        if (error instanceof ApiClientError && error.status === 404) return
        delay = 3000
      }
      timer = window.setTimeout(() => { void read() }, delay)
    }

    setLoadError('')
    setExportError('')
    void read()
    return () => {
      lifetime.abort()
      window.clearTimeout(timer)
    }
  }, [api, groupId, online, refresh])

  async function launch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!online || busy || !scenarioId || seed.trim() === '' || !Number.isSafeInteger(Number(seed))) return
    const body = { scenario_id: scenarioId, seed: Number(seed), overrides: {} }
    const inputs = JSON.stringify(body)
    if (retry.current?.inputs !== inputs) {
      const random = crypto.getRandomValues(new Uint32Array(4))
      retry.current = { inputs, key: `experiment:${Array.from(random).join('-')}` }
    }
    setBusy(true)
    setOperationError('')
    try {
      const created = await api.createExperiment(body, retry.current.key)
      retry.current = undefined
      setGroup(created)
      selectGroup(created.id)
    } catch (error) {
      setOperationError(error instanceof Error ? error.message : 'Не удалось запустить эксперимент.')
    } finally {
      setBusy(false)
    }
  }

  async function resume() {
    if (!online || busy || !resumable) return
    setBusy(true)
    setOperationError('')
    try {
      await api.resumeExperiment(groupId)
      setRefresh((value) => value + 1)
    } catch (error) {
      setOperationError(error instanceof Error ? error.message : 'Не удалось продолжить эксперимент.')
    } finally {
      setBusy(false)
    }
  }

  async function download() {
    if (!online || busy || !current?.comparison) return
    setBusy(true)
    setExportError('')
    try {
      downloadComparison(await api.exportExperiment(current.id), current.comparison.id)
    } catch (error) {
      setExportError(`Не удалось скачать сравнение. ${error instanceof Error ? error.message : 'Повторите попытку.'}`)
    } finally {
      setBusy(false)
    }
  }

  return <section className="analysis-workspace comparison-workspace" aria-labelledby="experiment-title">
    <h2 id="experiment-title">Эксперимент политик</h2>
    <form className="run-fields" onSubmit={launch}>
      <label>Сценарий эксперимента
        <select value={scenarioId} disabled={busy || !scenarios.length} onChange={(event) => setScenario(event.target.value)}>
          {!scenarios.length && <option value="">Нет доступных сценариев</option>}
          {scenarios.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <label>Seed эксперимента
        <input type="number" required step="1" min={Number.MIN_SAFE_INTEGER} max={Number.MAX_SAFE_INTEGER}
          value={seed} disabled={busy} onChange={(event) => setSeed(event.target.value)} />
      </label>
      <button className="button primary" disabled={!online || busy || !scenarioId}>Запустить эксперимент</button>
    </form>
    {operationError && <p role="alert">{operationError}</p>}
    {loadError && <div className="run-fields">
      <p role="alert">{loadError}</p>
      <button className="button secondary" type="button" disabled={!online}
        onClick={() => setRefresh((value) => value + 1)}>Повторить загрузку группы</button>
    </div>}
    {!online && <p role="status">Соединение потеряно.</p>}
    {groupId && !current && !loadError && online && <p role="status">Загружаем группу…</p>}
    {current && <>
      <p>Группа <code>{current.id}</code> · <span role="status">{runStatuses[current.status]}</span></p>
      {!current.comparison && <>
        <p>Сценарий {current.inputs.scenario_id} · seed {current.inputs.seed} · хеш внешних событий <code>{current.manifest_hash}</code></p>
        <p role="status">{current.status === 'failed'
          ? 'Эксперимент завершился с ошибкой. Сравнение недоступно.'
          : 'Сравнение и JSON будут доступны после завершения всех прогонов группы.'}</p>
      </>}
      {resumable && <button className="button secondary" type="button" disabled={!online || busy} onClick={() => { void resume() }}>Продолжить эксперимент</button>}
      <ul className="experiment-progress">
        {current.runs.map((run) => <li key={run.run_id}>
          <label>{run.policy} · {policyLabels[run.policy]}
            <progress value={run.simulation_seconds} max={run.duration_seconds} />
          </label>
          <span>{runStatuses[run.status]} · {run.simulation_seconds} из {run.duration_seconds} с</span>
          {(run.status === 'completed' || run.status === 'failed') &&
            <ExperimentJournal api={api} runId={run.run_id} policyLabel={run.policy} />}
        </li>)}
      </ul>
      {current.comparison && <ComparisonResult result={current.comparison} download={() => { void download() }} downloadDisabled={!online || busy}
        runIds={Object.fromEntries(current.runs.map((run) => [run.policy, run.run_id]))} />}
      {exportError && <p role="alert">{exportError}</p>}
    </>}
  </section>
}
