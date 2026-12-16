export type Coordinate = [number, number]
export type TrainingLineId = '31У' | '32У'

export const trainingLines = {
  '31У': {
    id: '31У', name: 'Ак-Жар — БЧК', active: 5, minimum: 5, reserve: 0, interval: 8, load: 64,
  },
  '32У': {
    id: '32У', name: 'Дордой — Фере', active: 3, minimum: 4, reserve: 1, interval: 12, load: 100,
  },
} as const

export const sourceLine = trainingLines['31У']
export const affectedLine = trainingLines['32У']
export const transferPoint = { name: 'Улица Витебская', position: [74.6123964, 42.9101059] as Coordinate }
export const capacityProblem = {
  from: transferPoint.name, to: 'Улица Фере', bus: 'Б-32-03', passengers: 70, capacity: 70, waiting: 11,
}
export const transferBus = 'Б-31-05'
export const reserveBus = 'Р-32-01'
export const trainingTime = '08:24'
// The figures are illustrative estimates for the next 30 minutes.
export const trainingForecast = {
  arrivalMinutes: 6,
  affectedInterval: 9,
  affectedLoad: 82,
  sourceInterval: 10,
  sourceLoad: 80,
}
export const trainingBranch: Coordinate[] = [
  [74.637, 42.948], [74.632, 42.94], [74.632, 42.927], [74.624, 42.927],
  [74.624, 42.916], [74.617, 42.916], [74.617, 42.9102], transferPoint.position,
  [74.612593, 42.9070366],
]
