export type Coordinate = [number, number]
export type TrainingLineId = '31У' | '32У'

export const trainingLines = {
  '31У': {
    id: '31У', name: 'Ак-Жар — Витебская', active: 5, minimum: 5, reserve: 0, interval: 8, load: 64,
  },
  '32У': {
    id: '32У', name: 'Витебская — ЦУМ', active: 3, minimum: 4, reserve: 1, interval: 12, load: 100,
  },
} as const

export const sourceLine = trainingLines['31У']
export const affectedLine = trainingLines['32У']
export const transferPoint = { name: 'Улица Витебская', position: [74.6123964, 42.9101059] as Coordinate }
export const capacityProblem = {
  from: transferPoint.name, to: 'Улица Фере', bus: '№ 3203', passengers: 70, capacity: 70, waiting: 11,
}
export const transferBus = 'Автобус № 3105'
export const reserveBus = 'Резерв № 3201'
export const trainingTime = '08:24'
// The figures are illustrative estimates for the next 30 minutes.
export const trainingForecast = {
  arrivalMinutes: 6,
  affectedInterval: 9,
  affectedLoad: 82,
  sourceInterval: 10,
  sourceLoad: 80,
}
