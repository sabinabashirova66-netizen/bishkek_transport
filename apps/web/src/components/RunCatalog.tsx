import { useEffect, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { RunFilters, RunMode, RunPage, Scenario } from '../api/types'
import { policyLabels } from './Comparison'
import { runStatuses } from './RunControls'

const pageSize = 10
const modes: Record<RunMode, string> = { manual: 'Ручной', automatic: 'Автоматический' }
const date = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Bishkek' })
type PageRequest = { filters: RunFilters; cursors: string[] }
type PageResult = { request: PageRequest } & ({ page: RunPage } | { error: string })

export function RunCatalog({ api, scenarios, online, openRun, openGroup }: {
  api: ApiClient
  scenarios: Scenario[]
  online: boolean
  openRun: (id: string) => void
  openGroup: (id: string) => void
}) {
  const [request, setRequest] = useState<PageRequest>({ filters: {}, cursors: [] })
  const [result, setResult] = useState<PageResult>()
  const { filters, cursors } = request
  const current = online && result?.request === request ? result : undefined
  const page = current && 'page' in current ? current.page : undefined
  const next = page?.next_after
  const filtered = Boolean(filters.scenario_id || filters.status || filters.run_mode)

  useEffect(() => {
    if (!online) return
    const controller = new AbortController()
    api.listRuns(request.filters, pageSize, request.cursors.at(-1), controller.signal).then((page) => {
      if (!controller.signal.aborted) setResult({ request, page })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResult({
        request, error: error instanceof Error ? error.message : 'Сервер временно недоступен.',
      })
    })
    return () => controller.abort()
  }, [api, online, request])

  function filter(nextFilters: RunFilters) {
    setRequest({ filters: nextFilters, cursors: [] })
  }

  return <section className="analysis-workspace comparison-workspace" aria-labelledby="catalog-title">
    <h2 id="catalog-title">Каталог прогонов</h2>
    <div className="run-fields">
      <label>Сценарий
        <select aria-label="Сценарий" value={filters.scenario_id ?? ''} onChange={(event) => {
          filter({ ...filters, scenario_id: event.target.value || undefined })
        }}>
          <option value="">Все сценарии</option>
          {scenarios.map((scenario) => <option key={scenario.id} value={scenario.id}>{scenario.title}</option>)}
        </select>
      </label>
      <label>Статус
        <select aria-label="Статус" value={filters.status ?? ''} onChange={(event) => {
          filter({ ...filters, status: (event.target.value || undefined) as RunFilters['status'] })
        }}>
          <option value="">Все статусы</option>
          {Object.entries(runStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label>Режим
        <select aria-label="Режим" value={filters.run_mode ?? ''} onChange={(event) => {
          filter({ ...filters, run_mode: (event.target.value || undefined) as RunFilters['run_mode'] })
        }}>
          <option value="">Все режимы</option>
          {Object.entries(modes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {filtered && <button className="button secondary" type="button" onClick={() => filter({})}>Сбросить фильтры</button>}
    </div>
    {!online && <p role="alert">Соединение потеряно. Каталог обновится после восстановления связи.</p>}
    {online && !current && <p role="status">Загружаем каталог…</p>}
    {current && 'error' in current && <div className="run-fields">
      <p role="alert">Не удалось загрузить каталог. {current.error}</p>
      <button className="button secondary" type="button" onClick={() => setRequest({ ...request })}>Повторить загрузку каталога</button>
    </div>}
    {page?.items.length === 0 && <p role="status">{filtered ? 'По выбранным фильтрам прогонов нет.' : cursors.length ? 'На этой странице прогонов нет.' : 'В каталоге пока нет прогонов.'}</p>}
    {!!page?.items.length && <div className="comparison-table run-catalog-table" role="region" aria-label="Список прогонов" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">Прогон</th><th scope="col">Сценарий</th><th scope="col">Политика</th><th scope="col">Режим</th><th scope="col">Статус</th><th scope="col">Создан · Бишкек</th><th scope="col">Эксперимент</th></tr></thead>
        <tbody>{page.items.map((run) => {
          const groupId = run.experiment_group_id
          return <tr key={run.id}>
            <th scope="row">
              <button className="button secondary" type="button" onClick={() => openRun(run.id)}>Открыть прогон</button>
              <code>{run.id}</code>
            </th>
            <td>{scenarios.find((scenario) => scenario.id === run.scenario_id)?.title ?? run.scenario_id}</td>
            <td>{policyLabels[run.policy]} · seed {run.seed}</td>
            <td>{modes[run.run_mode]}</td>
            <td>{runStatuses[run.status]}</td>
            <td><time dateTime={run.created_at}>{date.format(new Date(run.created_at))}</time></td>
            <td>{groupId ? <button className="button secondary" type="button"
              onClick={() => openGroup(groupId)}>Открыть группу</button> : '—'}</td>
          </tr>
        })}</tbody>
      </table>
    </div>}
    {(cursors.length > 0 || next) && <nav className="run-fields catalog-pages" aria-label="Страницы каталога">
      <button className="button secondary" type="button" disabled={!cursors.length}
        onClick={() => setRequest({ filters, cursors: cursors.slice(0, -1) })}>Назад</button>
      <span role="status">Страница {cursors.length + 1}</span>
      <button className="button secondary" type="button" disabled={!next}
        onClick={() => next && setRequest({ filters, cursors: [...cursors, next] })}>Далее</button>
    </nav>}
  </section>
}
