export function vehicleName(id: string): string {
  const bus = /^bus-(\d+)(?:-(\d+))?$/i.exec(id)
  if (bus) return `Автобус № ${bus[1]}${bus[2] ?? ''}`
  const reserve = /^reserve-(\d+)$/i.exec(id)
  if (reserve) return `Резервный автобус № ${reserve[1]}`
  return id
}

export function loadPercent(passengers: number | null, capacity: number): number | null {
  return passengers === null || capacity <= 0 ? null : Math.round(passengers / capacity * 100)
}

export function loadLevel(percent: number | null): 'unknown' | 'critical' | 'warning' | 'stable' {
  if (percent === null) return 'unknown'
  if (percent >= 90) return 'critical'
  return percent >= 80 ? 'warning' : 'stable'
}
