import type { DashboardBootstrap } from './dashboard'
// Только среда разработки. Здесь нет измерений, геометрии или результатов Бишкека.
export const fixtureDashboard: DashboardBootstrap = {
  health: { status: 'ok', database: 'ok' },
  network: { version: 'b1-no-map', stops: [], routes: [], approved_turnbacks: [], attribution: 'Геоданные ещё не подключены' },
  scenarios: { items: [{ id: 'illustrative-morning', title: 'Учебное утро · каркас', description: 'Сценарий нужен только для проверки интерфейса; числовых измерений и геометрии в B1 нет.', route_id: 'route-pending-b2', config_version: 'b1', illustrative: true }] },
}
