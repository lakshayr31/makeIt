import { useEffect, useState } from 'react'
import { ApiError, getRun, watchRun } from './api'
import { isLive } from './runView'
import type { RunRecord } from './types'

interface Snapshot {
  id: string
  run: RunRecord | null
  notFound: boolean
  now: number
}

const RECONNECT_FIRST_MS = 1000
const RECONNECT_MAX_MS = 5000

function emptySnapshot(id: string): Snapshot {
  return { id, run: null, notFound: false, now: Date.now() }
}

export function useRun(id: string) {
  const [snapshot, setSnapshot] = useState(() => emptySnapshot(id))
  const { run, notFound, now } = snapshot.id === id ? snapshot : emptySnapshot(id)
  const live = run !== null && isLive(run)

  useEffect(() => {
    const initial = emptySnapshot(id)
    setSnapshot((previous) => previous.id === id ? previous : initial)
    let cancelled = false
    let unsubscribe = () => {}
    let reconnectTimer: number | undefined
    let reconnectDelay = RECONNECT_FIRST_MS

    function receive(run: RunRecord) {
      if (cancelled) return
      reconnectDelay = RECONNECT_FIRST_MS
      const next = { id, run, notFound: false, now: Date.now() }
      setSnapshot((previous) => {
        if (previous.id === id && previous.run && previous.run.seq > run.seq) return previous
        return next
      })
    }

    function connect() {
      unsubscribe = watchRun(id, receive, onLost)
    }

    // The server never ends the stream on its own, so a closed stream means the backend restarted
    // or the network dropped. Read the run once, then keep reconnecting until the stream is back;
    // otherwise a restart (the "Stopped … Resume" case) would leave this page frozen until a reload.
    async function onLost() {
      if (cancelled) return
      unsubscribe()
      try {
        receive(await getRun(id))
      } catch (error) {
        if (cancelled) return
        if (error instanceof ApiError && error.status === 404) {
          setSnapshot((previous) => previous.id === id && !previous.run
            ? { ...previous, notFound: true }
            : previous)
          return
        }
      }
      if (cancelled) return
      reconnectTimer = window.setTimeout(connect, reconnectDelay)
      reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS)
    }

    connect()
    return () => {
      cancelled = true
      window.clearTimeout(reconnectTimer)
      unsubscribe()
    }
  }, [id])

  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => {
      const now = Date.now()
      setSnapshot((previous) => ({ ...previous, now }))
    }, 500)
    return () => window.clearInterval(timer)
  }, [id, live])

  return { run, notFound, now }
}
