import { useEffect, useState } from 'react'
import { listRuns } from './api'
import { fmtAgo, fmtCost } from './format'
import type { RunStatus, RunSummary } from './types'
import './home-runs.css'

const STATUS_LABELS: Record<RunStatus, string> = {
  running: 'Making',
  waiting_answers: 'Needs answers',
  waiting_plan: 'Check choices',
  done: 'Done',
  error: 'Failed',
  interrupted: 'Stopped',
}

export function RecentRuns() {
  const [runs, setRuns] = useState<RunSummary[]>([])

  useEffect(() => {
    let mounted = true
    listRuns().then((items) => {
      if (mounted) setRuns(items)
    }).catch(() => {
      // The section stays hidden when recent ad sets cannot be loaded.
    })
    return () => { mounted = false }
  }, [])

  if (!runs.length) return null

  return (
    <section>
      <h2>Recent ad sets</h2>
      <div className="design-grid">
        {runs.map(({ id, thumbnail, source_url, brief, status, created_at, versions, cost_usd }) => (
          <a key={id} className="design-card recent-card" href={`#/run/${id}`} title={brief}>
            <div className="design-thumb">
              <img src={thumbnail ?? source_url} alt="" loading="lazy" />
            </div>
            <div className="design-meta recent-meta">
              <span className={`recent-status recent-status-${status}`}>{STATUS_LABELS[status]}</span>
              <span className="muted">
                {fmtAgo(created_at)} · {versions} {versions === 1 ? 'version' : 'versions'}
                {cost_usd !== null && ` · est. ${fmtCost(cost_usd)}`}
              </span>
            </div>
          </a>
        ))}
      </div>
    </section>
  )
}
