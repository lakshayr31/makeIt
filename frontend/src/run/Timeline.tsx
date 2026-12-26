import { Check, Circle, CircleAlert, CirclePause, LoaderCircle, Minus } from 'lucide-react'
import type { StepRef } from './format'
import type { TimelineGroup } from './runView'

const statusIcons = {
  done: Check,
  running: LoaderCircle,
  pending: Circle,
  waiting: CirclePause,
  error: CircleAlert,
  skipped: Minus,
}

function sameStep(ref: StepRef, selected: StepRef | null): boolean {
  if (!selected || ref.stepId !== selected.stepId) return false
  if (ref.kind === 'run') return selected.kind === 'run'
  return selected.kind === 'attempt' && ref.version === selected.version && ref.attempt === selected.attempt
}

interface TimelineProps {
  groups: TimelineGroup[]
  selected: StepRef | null
  onOpenStep: (ref: StepRef) => void
}

export function Timeline({ groups, selected, onOpenStep }: TimelineProps) {
  return (
    <section className="run-timeline" aria-label="Timeline">
      {groups.map(({ title, rows }) => (
        <div className="run-timeline-group" key={title ?? 'run'}>
          {title && <h2 className="run-timeline-title">{title}</h2>}
          {rows.map((row) => {
            const Icon = statusIcons[row.status]
            return (
              <button
                key={row.ref.stepId}
                type="button"
                className={`run-step run-step-${row.status}`}
                aria-current={sameStep(row.ref, selected) || undefined}
                onClick={() => onOpenStep(row.ref)}
                title={row.detail || undefined}
              >
                <Icon className="run-step-icon" size={15} role="img" aria-label={row.status} />
                <span>{row.label}</span>
                <span className="run-step-stat">{row.secs}</span>
                <span className="run-step-stat">{row.cost && `est. ${row.cost}`}</span>
                {row.error && <span className="run-step-message">{row.error}</span>}
              </button>
            )
          })}
        </div>
      ))}
    </section>
  )
}
