import { useState, type FormEvent } from 'react'
import type { ControlRequest, Policy, Run, RunStatus, Scenario } from '../api/types'
import { policies, policyLabels } from './Comparison'

export const runStatuses: Record<RunStatus, string> = {
  created: 'Создан', running: 'Выполняется', paused: 'На паузе', completed: 'Завершён', failed: 'Ошибка прогона',
}

export function RunControls({ scenarios, run, runId, status, disabled, create, selectRun, control, step }: {
  scenarios: Scenario[]
  run?: Run
  runId: string
  status?: RunStatus
  disabled: boolean
  create: (scenario: string, policy: Policy, seed: number) => void
  selectRun: (id: string) => void
  control: (body: ControlRequest) => void
  step: () => void
}) {
  const [scenario, setScenario] = useState('')
  const [policy, setPolicy] = useState<Policy>('FIXED')
  const [seed, setSeed] = useState('42')
  const [draft, setDraft] = useState(runId)
  const [speed, setSpeed] = useState<number>()
  const selectedScenario = scenarios.some((item) => item.id === scenario) ? scenario : scenarios[0]?.id ?? ''
  const selectedSpeed = speed ?? run?.speed ?? 1
  const action = status === 'running' ? 'pause' : status === 'paused' ? 'resume' : 'run'
  const seedValid = seed.trim() !== '' && Number.isSafeInteger(Number(seed))

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!disabled && selectedScenario && seedValid) create(selectedScenario, policy, Number(seed))
  }

  return <section className="filters run-controls" aria-label="Управление прогонами">
    <form className="run-fields" onSubmit={submit}>
      <label>Сценарий<select aria-label="Сценарий" value={selectedScenario} onChange={(event) => setScenario(event.target.value)} disabled={disabled || !scenarios.length}>
        {!scenarios.length && <option value="">Нет сценариев</option>}
        {scenarios.map(({ id, title }) => <option value={id} key={id}>{title}</option>)}
      </select></label>
      <label>Политика<select aria-label="Политика" value={policy} onChange={(event) => setPolicy(event.target.value as Policy)} disabled={disabled}>
        {policies.map((item) => <option key={item} value={item}>{policyLabels[item]}</option>)}
      </select></label>
      <label>Начальное число (seed)<input type="number" required step={1} value={seed} onChange={(event) => setSeed(event.target.value)} disabled={disabled} /></label>
      <button className="button primary" disabled={disabled || !selectedScenario || !seedValid}>Создать прогон</button>
    </form>
    <form className="run-fields" onSubmit={(event) => { event.preventDefault(); if (!disabled && draft.trim()) selectRun(draft.trim()) }}>
      <label>Идентификатор прогона<input value={draft} onChange={(event) => setDraft(event.target.value)} required disabled={disabled} /></label>
      <button className="button secondary" disabled={disabled || !draft.trim() || draft.trim() === runId}>Открыть</button>
    </form>
    {runId && <div className="run-fields">
      <span role="status">{status ? runStatuses[status] : 'Загрузка прогона…'}{run && ` · ${policyLabels[run.policy]} · seed ${run.seed}`}</span>
      {status && status !== 'completed' && status !== 'failed' && <>
        <label>Скорость<select aria-label="Скорость" value={selectedSpeed} onChange={(event) => setSpeed(Number(event.target.value))} disabled={disabled}>
          {[...new Set([1, 2, 5, 10, 25, 50, 100, selectedSpeed])].sort((a, b) => a - b).map((item) => <option key={item} value={item}>{item}×</option>)}
        </select></label>
        <button type="button" className="button primary" disabled={disabled} onClick={() => control({ action, ...(action === 'pause' ? {} : { speed: selectedSpeed }) })}>
          {action === 'pause' ? 'Пауза' : action === 'resume' ? 'Продолжить' : 'Запустить'}
        </button>
        {status === 'running' && <button type="button" className="button secondary" disabled={disabled} onClick={() => control({ action: 'run', speed: selectedSpeed })}>Применить скорость</button>}
        <button type="button" className="button secondary" disabled={disabled || status === 'running'} onClick={step}>Шаг +60 с</button>
      </>}
    </div>}
  </section>
}
