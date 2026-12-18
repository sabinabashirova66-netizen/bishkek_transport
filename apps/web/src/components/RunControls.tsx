import { useState, type FormEvent } from 'react'
import type { ControlRequest, ObservationMode, Policy, Run, RunCreate, RunStatus, Scenario } from '../api/types'
import { ApiClientError } from '../api/client'
import { policies, policyLabels } from './Comparison'

export const runStatuses: Record<RunStatus, string> = {
  created: 'Создан', running: 'Выполняется', paused: 'На паузе', completed: 'Завершён', failed: 'Ошибка прогона',
}

const observationModes: Record<ObservationMode, string> = {
  door: 'Дверные счётчики',
  fare_complete: 'Полный карточный учёт · симуляция',
  fare_partial: 'Неполный карточный учёт · симуляция',
  sensor_failure: 'Отказ источников',
}
const numberFields = [
  ['demand_passengers_per_hour', 'Сценарный спрос, чел./ч'],
  ['capacity', 'Вместимость автобуса, чел.'],
  ['active_vehicles', 'Автобусы на линии'],
  ['reserve_vehicles', 'Резервные автобусы'],
  ['traffic_jitter_seconds', 'Случайная задержка на перегоне, до с'],
  ['fare_miss_rate', 'Доля пропусков регистрации'],
] as const
type NumberField = typeof numberFields[number][0]
const failureLabel = 'Отказ дверных счётчиков'

function fieldErrors(failure: unknown) {
  const errors: Record<string, string> = {}
  if (!(failure instanceof ApiClientError) || failure.status !== 422) return errors
  const { field, fields, field_errors } = failure.details ?? {}
  for (const path of [field, ...(Array.isArray(fields) ? fields : [])]) {
    if (typeof path === 'string') errors[path.slice(path.lastIndexOf('.') + 1)] = failure.message
  }
  if (field_errors && typeof field_errors === 'object') {
    for (const [key, message] of Object.entries(field_errors)) {
      if (typeof message === 'string') errors[key] = message
    }
  }
  return errors
}

function SavedSettings({ run }: { run: Run }) {
  const values = run.overrides ?? {}
  const mode = run.observation_mode ?? (values.observation_mode as ObservationMode | undefined)
  const rate = run.fare_miss_rate ?? values.fare_miss_rate
  return <dl className="saved-run-settings" aria-label="Параметры прогона">
    {numberFields.filter(([key]) => key !== 'fare_miss_rate' && values[key] !== undefined)
      .map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{values[key]}</dd></div>)}
    {mode && <div><dt>Источник наблюдений</dt><dd>{observationModes[mode]}</dd></div>}
    {mode === 'fare_partial' && <div><dt>Доля пропусков регистрации</dt><dd>{rate}</dd></div>}
    {(mode === 'fare_partial' || mode === 'door') && typeof values.door_counter_failure === 'boolean' &&
      <div><dt>Дверные счётчики</dt><dd>{values.door_counter_failure ? 'Отказ' : 'Работают'}</dd></div>}
  </dl>
}

export function RunControls({ scenarios, run, runId, status, disabled, create, selectRun, control, step }: {
  scenarios: Scenario[]
  run?: Run
  runId: string
  status?: RunStatus
  disabled: boolean
  create: (body: RunCreate, onError: (failure: unknown) => boolean) => void
  selectRun: (id: string) => void
  control: (body: ControlRequest) => void
  step: () => void
}) {
  const [scenario, setScenario] = useState('')
  const [policy, setPolicy] = useState<Policy>('FIXED')
  const [seed, setSeed] = useState('42')
  const [numbers, setNumbers] = useState<Partial<Record<NumberField, string>>>({})
  const [mode, setMode] = useState<ObservationMode>()
  const [failure, setFailure] = useState<boolean>()
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [draft, setDraft] = useState(runId)
  const [speed, setSpeed] = useState<number>()
  const selectedScenario = scenarios.find((item) => item.id === scenario) ?? scenarios[0]
  const defaults = selectedScenario?.defaults
  const observationMode = mode ?? defaults?.observation_mode ?? 'door'
  const partial = observationMode === 'fare_partial'
  const showDoorFailure = observationMode === 'door' || partial
  const doorFailure = failure ?? defaults?.door_counter_failure ?? false
  const visibleNumbers = numberFields.filter(([key]) => {
    if (key === 'fare_miss_rate') return partial
    if (key === 'traffic_jitter_seconds') return defaults?.traffic_jitter_seconds !== undefined
    return true
  })
  const numberValue = (key: NumberField) => numbers[key] ??
    String(defaults?.[key] ?? '')
  const selectedSpeed = speed ?? run?.speed ?? 1
  const action = status === 'running' ? 'pause' : status === 'paused' ? 'resume' : 'run'

  function clearErrors(...fields: string[]) {
    setErrors((previous) => Object.fromEntries(Object.entries(previous).filter(([key]) => !fields.includes(key))))
  }

  const errorProps = (key: string) => ({
    'aria-invalid': errors[key] ? true : undefined,
    'aria-describedby': errors[key] ? `run-error-${key}` : undefined,
  })
  const errorText = (key: string) => errors[key] && <small id={`run-error-${key}`} role="alert" className="run-field-error">{errors[key]}</small>

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (disabled || !selectedScenario) return
    const localErrors: Record<string, string> = {}
    const overrides: NonNullable<RunCreate['overrides']> = {}
    if (!seed.trim() || !Number.isSafeInteger(Number(seed))) localErrors.seed = 'Введите целое число.'
    if (defaults) {
      for (const [key] of visibleNumbers) {
        if (key === 'traffic_jitter_seconds' && numbers[key] === undefined) continue
        const raw = numberValue(key)
        const value = Number(raw)
        if (!raw.trim() || !Number.isFinite(value) || (key !== 'fare_miss_rate' && !Number.isSafeInteger(value))) {
          localErrors[key] = key === 'fare_miss_rate' ? 'Введите число.' : 'Введите целое число.'
        } else {
          overrides[key] = value
        }
      }
      overrides.observation_mode = observationMode
      if (showDoorFailure) overrides.door_counter_failure = doorFailure
    }
    setErrors(localErrors)
    if (Object.keys(localErrors).length) return
    create({ scenario_id: selectedScenario.id, policy, seed: Number(seed), run_mode: 'manual', overrides }, (error) => {
      const all = fieldErrors(error)
      const rendered = new Set(['seed', 'scenario_id', 'policy', 'observation_mode',
        ...visibleNumbers.map(([key]) => key), ...(showDoorFailure ? ['door_counter_failure'] : [])])
      setErrors(all)
      return Object.keys(all).length > 0 && Object.keys(all).every((key) => rendered.has(key))
    })
  }

  return <section className="filters run-controls" aria-label="Управление прогонами">
    <form className="run-fields" onSubmit={submit} noValidate>
      <label>Сценарий<select aria-label="Сценарий" value={selectedScenario?.id ?? ''} {...errorProps('scenario_id')} onChange={(event) => {
        setScenario(event.target.value)
        setNumbers({})
        setMode(undefined)
        setFailure(undefined)
        setErrors({})
      }} disabled={disabled || !scenarios.length}>
        {!scenarios.length && <option value="">Нет сценариев</option>}
        {scenarios.map(({ id, title }) => <option value={id} key={id}>{title}</option>)}
      </select>{errorText('scenario_id')}</label>
      <label>Политика<select aria-label="Политика" value={policy} {...errorProps('policy')} onChange={(event) => {
        setPolicy(event.target.value as Policy)
        clearErrors('policy')
      }} disabled={disabled}>
        {policies.map((item) => <option key={item} value={item}>{policyLabels[item]}</option>)}
      </select>{errorText('policy')}</label>
      <label>Начальное число (seed)<input type="number" required step={1} value={seed} {...errorProps('seed')} onChange={(event) => {
        setSeed(event.target.value)
        clearErrors('seed')
      }} disabled={disabled} />{errorText('seed')}</label>
      {defaults && <>
        {visibleNumbers.map(([key, label]) => <label key={key}>{label}
          <input name={key} aria-label={label} type="number" required step={key === 'fare_miss_rate' ? 'any' : 1}
            value={numberValue(key)} {...errorProps(key)} disabled={disabled} onChange={(event) => {
              setNumbers({ ...numbers, [key]: event.target.value })
              clearErrors(key, ...(key === 'active_vehicles' || key === 'reserve_vehicles' ? ['active_vehicles', 'reserve_vehicles'] : []))
            }} />
          {errorText(key)}
        </label>)}
        <label>Источник наблюдений<select name="observation_mode" value={observationMode} {...errorProps('observation_mode')}
          disabled={disabled} onChange={(event) => {
            const nextMode = event.target.value as ObservationMode
            setMode(nextMode)
            clearErrors('observation_mode', 'fare_miss_rate', 'door_counter_failure')
          }}>
          {Object.entries(observationModes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>{errorText('observation_mode')}</label>
        {showDoorFailure && <label className="run-checkbox">
          <input name="door_counter_failure" type="checkbox" checked={doorFailure} {...errorProps('door_counter_failure')}
            disabled={disabled} onChange={(event) => {
              setFailure(event.target.checked)
              clearErrors('door_counter_failure')
            }} />
          {failureLabel}{errorText('door_counter_failure')}
        </label>}
      </>}
      <button className="button primary" disabled={disabled || !selectedScenario}>Создать прогон</button>
    </form>
    <form className="run-fields" onSubmit={(event) => { event.preventDefault(); if (!disabled && draft.trim()) selectRun(draft.trim()) }}>
      <label>Идентификатор прогона<input value={draft} onChange={(event) => setDraft(event.target.value)} required disabled={disabled} /></label>
      <button className="button secondary" disabled={disabled || !draft.trim() || draft.trim() === runId}>Открыть</button>
    </form>
    {runId && <div className="run-fields">
      <span role="status">{status ? runStatuses[status] : 'Загрузка прогона…'}{run && ` · ${policyLabels[run.policy]} · seed ${run.seed}`}</span>
      {run && run.run_mode !== 'automatic' && status && status !== 'completed' && status !== 'failed' && <>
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
    {run && <SavedSettings run={run} />}
  </section>
}
