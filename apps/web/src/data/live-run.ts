import { useCallback, useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../api/client'
import type { RunEvent, Snapshot } from '../api/types'

type Transport = 'connecting' | 'stream' | 'polling' | 'offline' | 'finished'

export function useLiveRun(api: ApiClient, runId: string, online: boolean) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [transport, setTransport] = useState<Transport>('connecting')
  const [error, setError] = useState('')
  const update = useRef<() => void>()
  const latest = snapshot?.run_id === runId ? snapshot : undefined
  const terminal = latest?.status === 'completed' || latest?.status === 'failed'
  const settled = terminal && !latest?.driver_commands?.some((command) => !command.acknowledged_at)

  const publish = useCallback((next: Snapshot) => {
    if (next.run_id !== runId) return
    setSnapshot((previous) => previous?.run_id === runId && previous.sequence > next.sequence ? previous : next)
  }, [runId])

  const refresh = useCallback(() => update.current?.(), [])

  useEffect(() => {
    if (!runId || !online || settled) return
    const controller = new AbortController()
    let pending = false
    let dirty = true
    let streamHealthy = false
    let nextPoll = 0
    let lastEvent = 0
    setTransport('connecting')

    const sync = async () => {
      if (pending || controller.signal.aborted || (!dirty && Date.now() < nextPoll)) return
      pending = true
      dirty = false
      try {
        const next = await api.snapshot(runId, controller.signal)
        if (!controller.signal.aborted) {
          publish(next)
          setError('')
        }
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(failure instanceof Error ? failure.message : 'Не удалось получить снимок прогона')
        }
      } finally {
        pending = false
        nextPoll = Date.now() + (streamHealthy ? 4000 : 1000)
      }
    }

    update.current = () => { dirty = true; void sync() }
    void sync()
    const timer = window.setInterval(() => { void sync() }, 500)
    const stream = terminal || typeof EventSource === 'undefined' ? undefined : new EventSource(api.streamUrl(runId))
    if (!stream) setTransport('polling')
    if (stream) {
      stream.onopen = () => {
        streamHealthy = true
        setTransport('stream')
        dirty = true
      }
      stream.addEventListener('run_event', (message: MessageEvent<string>) => {
        try {
          const event = JSON.parse(message.data) as RunEvent
          if (event.run_id !== runId || !Number.isSafeInteger(event.sequence) || event.sequence <= lastEvent) return
          lastEvent = event.sequence
          dirty = true
        } catch {
          dirty = true
        }
      })
      stream.onerror = () => {
        // EventSource reconnects with its Last-Event-ID. Poll while it reconnects.
        streamHealthy = false
        setTransport('polling')
        dirty = true
      }
    }

    return () => {
      update.current = undefined
      controller.abort()
      window.clearInterval(timer)
      stream?.close()
    }
  }, [api, online, publish, runId, settled, terminal])

  return { snapshot: latest, publish, refresh, error, transport: settled ? 'finished' as const : online ? transport : 'offline' as const }
}
