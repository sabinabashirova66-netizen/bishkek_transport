import type { Network } from '../api/types'
import type { DashboardBootstrap } from './dashboard'

// Только среда разработки. Геометрия реальна (OSM), но трасса, остановки и нагрузки сценарные.
export async function loadFixtureDashboard(): Promise<DashboardBootstrap> {
  const response = await fetch('/data/map/network.json')
  if (!response.ok) throw new Error('Не удалось загрузить локальную сеть B2')
  return {
    health: { status: 'ok', database: 'ok' },
    network: await response.json() as Network,
    scenarios: { items: [{ id: 'illustrative-morning', title: 'Учебное утро · коридор B2', description: 'Геометрия улиц взята из OSM; маршрут, остановки и загрузка предназначены только для проверки интерфейса.', route_id: 'route-31-study-akzhar-ibraimova-outbound', config_version: 'b2-map-1', illustrative: true }] },
  }
}
