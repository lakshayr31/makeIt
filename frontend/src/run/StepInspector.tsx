import type { RunRecord } from './types'
import { type StepRef, stepTitle } from './format'

/** Drawer showing exactly what went into and came out of one step (docs/v2/tdd.md §6.3).
 *  CONTRACT STUB — owned by the fe-results task, which replaces the body and keeps these props.
 *  It re-reads the step from every new `run` snapshot (format.resolveStep), so it updates while the step runs. */
export interface StepInspectorProps {
  run: RunRecord
  stepRef: StepRef
  onClose: () => void
}

export function StepInspector({ run, stepRef, onClose }: StepInspectorProps) {
  return (
    <aside className="step-inspector-stub">
      {stepTitle(run, stepRef)} <button onClick={onClose}>Close</button>
    </aside>
  )
}
