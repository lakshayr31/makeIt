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
    let fetchedFallback = false

    function receive(run: RunRecord) {
      if (cancelled) return
      const next = { id, run, notFound: false, now: Date.now() }
      setSnapshot((previous) => {
        if (previous.id === id && previous.run && previous.run.seq > run.seq) return previous
        return next
      })
    }

    async function onLost() {
      if (cancelled || fetchedFallback) return
      fetchedFallback = true
      try {
        receive(await getRun(id))
      } catch (error) {
        if (cancelled || !(error instanceof ApiError) || error.status !== 404) return
        setSnapshot((previous) => previous.id === id && !previous.run
          ? { ...previous, notFound: true }
          : previous)
      }
    }

    const unsubscribe = watchRun(id, receive, onLost)
    return () => {
      cancelled = true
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
