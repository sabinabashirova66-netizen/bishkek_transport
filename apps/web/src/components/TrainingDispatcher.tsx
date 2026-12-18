import { useCallback, useRef, useState } from 'react'
import {
  affectedLine, capacityProblem, reserveBus, sourceLine, trainingForecast as forecast, trainingLines,
  trainingTime, transferBus, transferPoint,
} from '../data/training-lines'
import { loadLevel } from '../data/vehicles'
import { LiveMap, type TrainingMapSelection } from './LiveMap'

export function LineMetrics({ interval, intervalLabel = 'Интервал', load, loadLabel = 'Загрузка', active, reserve }: {
  interval: string; intervalLabel?: string; load: string; loadLabel?: string; active: number | string; reserve: number | string
}) {
  return <dl className="line-metrics">
    <div><dt>{intervalLabel}</dt><dd>{interval}</dd></div>
    <div><dt>{loadLabel}</dt><dd><span className="load-value" data-level={loadLevel(load.endsWith('%') ? Number.parseFloat(load.replace(',', '.')) : null)}>{load}</span></dd></div>
    <div><dt>На линии</dt><dd>{active}</dd></div>
    <div><dt>Доступный резерв</dt><dd>{reserve}</dd></div>
  </dl>
}

export function TrainingDispatcher() {
  const [selected, setSelected] = useState<TrainingMapSelection>({ lineId: affectedLine.id, kind: 'problem' })
  const [reserveReleased, setReserveReleased] = useState(false)
  const decisions = useRef<HTMLElement>(null)
  const transfer = useRef<HTMLElement>(null)
  const selectedLine = trainingLines[selected.lineId]
  const needsHelp = selected.lineId === affectedLine.id
  const sourceAfter = sourceLine.active - 1
  const targetAfter = affectedLine.active + 1
  const transferBlocked = sourceAfter < sourceLine.minimum

  const selectMap = useCallback((selection: TrainingMapSelection) => {
    setSelected(selection)
    const destination = selection.kind === 'transfer' ? transfer : decisions
    if (selection.kind === 'problem' || selection.kind === 'transfer') {
      window.requestAnimationFrame(() => destination.current?.focus())
    }
  }, [])

  return <section className="line-workspace" aria-labelledby="overview-title">
    <div className="overview-heading">
      <div><h2 id="overview-title">Обзор линий</h2><p>Демонстрационный снимок · {trainingTime}</p></div>
      <a href="#dispatcher-runs">Создать прогон ↓</a>
    </div>
    <div className="line-overview">
      {[affectedLine, sourceLine].map((line) => {
        const affected = line.id === affectedLine.id
        const released = affected && reserveReleased
        return <article key={line.id} className="line-card" data-selected={selected.lineId === line.id} data-tone={affected ? 'critical' : 'stable'}>
          <button type="button" className="line-select" aria-pressed={selected.lineId === line.id} aria-controls="selected-line"
            onClick={() => setSelected({ lineId: line.id, kind: 'line' })}>
            <span className="line-number">{line.id}</span><strong>{line.name}</strong>
            <span className="line-arrow" aria-hidden="true">↗</span>
          </button>
          <div className="line-status-row">{affected
            ? <button type="button" className="line-status critical" onClick={() => selectMap({ lineId: line.id, kind: 'problem' })}>Дефицит вместимости <span aria-hidden="true">↗</span></button>
            : <span className="line-status stable">Движение стабильное</span>}</div>
          <LineMetrics interval={`${line.interval} мин`} load={`${line.load}%`}
            active={line.active + Number(released)} reserve={line.reserve - Number(released)} />
        </article>
      })}
    </div>

    <div className="dispatcher-columns">
      <section className="selected-line" id="selected-line" aria-labelledby="selected-line-title" aria-live="polite">
        <p className="section-label">Выбранная линия</p>
        <h2 id="selected-line-title"><span className={`line-number ${needsHelp ? 'critical' : 'stable'}`}>{selectedLine.id}</span> {selectedLine.name}</h2>
        {needsHelp ? <div className="line-cause">
          <strong>{capacityProblem.from} → {capacityProblem.to}</strong>
          <p>Автобус <b>{capacityProblem.bus}</b> заполнен ({capacityProblem.passengers} из {capacityProblem.capacity}). На остановке остались {capacityProblem.waiting} пассажиров.</p>
        </div> : <p>{selected.kind === 'bus' ? `Автобус ${selected.name} на линии. ` : ''}На линии {sourceLine.active} машин при минимуме {sourceLine.minimum}.</p>}
      </section>
      <aside className="dispatcher-actions" aria-labelledby="actions-title" ref={decisions} tabIndex={-1}>
        <header className="card-heading">
          <div><h2 id="actions-title">Панель действий</h2><p>Линия {selectedLine.id} · {selectedLine.name}</p></div>
          {needsHelp && <span className="action-count">{reserveReleased ? '0 доступных' : '1 доступно'}</span>}
        </header>
        {needsHelp ? <div className="training-actions-body">
          <article className="training-option" aria-labelledby="reserve-title">
            <header><h3 id="reserve-title">Выпустить резерв</h3>
              <span className="line-status stable">{reserveReleased ? 'Выпущен в демо' : 'Доступно в демо'}</span></header>
            <p><strong>{reserveBus}</strong> · выход на линию {affectedLine.id} через остановку «{transferPoint.name}».</p>
            <details className="forecast-box">
              <summary>Прогноз на 30 минут</summary>
              <p>До участка с дефицитом — {forecast.arrivalMinutes} мин. Интервал {affectedLine.interval} → {forecast.affectedInterval} мин, загрузка {affectedLine.load} → {forecast.affectedLoad}%.</p>
            </details>
            {reserveReleased
              ? <p role="status">Резерв назначен. На линии стало {targetAfter} автобуса.</p>
              : <button type="button" className="button primary" onClick={() => setReserveReleased(true)}>Выпустить резерв в демо</button>}
          </article>
          <article className="training-option" aria-labelledby="transfer-title" ref={transfer} tabIndex={-1}>
            <header><h3 id="transfer-title">Перевести автобус на другую линию</h3>
              <span className="line-status critical">Недоступно</span></header>
            <dl className="transfer-facts">
              <div><dt>Автобус</dt><dd>{transferBus}</dd></div>
              <div><dt>Перевод</dt><dd>{sourceLine.id} {sourceLine.name} → {affectedLine.id} {affectedLine.name}</dd></div>
              <div><dt>Точка перехода</dt><dd>{transferPoint.name}</dd></div>
            </dl>
            <details className="forecast-box">
              <summary>Прогноз при переводе · 30 минут</summary>
              <p><strong>{sourceLine.id}</strong> · интервал {sourceLine.interval} → {forecast.sourceInterval} мин, загрузка {sourceLine.load} → {forecast.sourceLoad}%, машин {sourceLine.active} → {sourceAfter}.</p>
              {reserveReleased
                ? <p><strong>{affectedLine.id}</strong> · ещё +1 машина ({targetAfter} → {targetAfter + 1}). Для совместного выпуска и перевода прогноза интервала и загрузки нет.</p>
                : <p><strong>{affectedLine.id}</strong> · интервал {affectedLine.interval} → {forecast.affectedInterval} мин, загрузка {affectedLine.load} → {forecast.affectedLoad}%, машин {affectedLine.active} → {targetAfter}.</p>}
            </details>
            {transferBlocked && <p className="transfer-block" id="transfer-block">На линии {sourceLine.id} останется {sourceAfter} машины при минимуме {sourceLine.minimum}.</p>}
            <button type="button" className="button secondary" disabled aria-describedby="transfer-block">Перевести автобус</button>
          </article>
        </div> : <p className="training-actions-body">Линия работает стабильно. Вмешательство не требуется.</p>}
      </aside>
      <section className="map-card" aria-labelledby="map-title">
        <div className="card-heading"><h2 id="map-title">Карта линий</h2><span>На маркере автобуса · % занятых мест</span></div>
        <LiveMap demo={false} onTrainingSelection={selectMap} trainingLine={selected.lineId}
          trainingProblem={needsHelp} reserveReleased={reserveReleased} />
      </section>
    </div>
  </section>
}
