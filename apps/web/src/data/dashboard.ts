import { ApiClient } from '../api/client'
import type { Health, Network, ScenarioCatalog } from '../api/types'
export interface DashboardBootstrap { health: Health; network: Network; scenarios: ScenarioCatalog }
export interface DashboardDataSource { load(): Promise<DashboardBootstrap>; readonly kind: 'api' | 'fixture' }
class ApiDashboardDataSource implements DashboardDataSource {
  readonly kind = 'api' as const
  constructor(private readonly client: ApiClient) {}
  async load(): Promise<DashboardBootstrap> {
    const [health, network, scenarios] = await Promise.all([this.client.health(), this.client.network(), this.client.scenarios()])
    return { health, network, scenarios }
  }
}
export function createDashboardDataSource(): DashboardDataSource {
  if (import.meta.env.DEV && import.meta.env.VITE_DATA_SOURCE === 'fixture') return { kind: 'fixture', async load() { const { loadFixtureDashboard } = await import('./fixture-adapter'); return loadFixtureDashboard() } }
  return new ApiDashboardDataSource(new ApiClient(import.meta.env.VITE_API_URL || '/api/v1'))
}
