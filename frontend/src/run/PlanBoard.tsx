import type { Catalog, Plan, PlanError } from './types'

/** The plan as a board: one column per version, one row per choice (docs/v2/tdd.md §6.2).
 *  CONTRACT STUB — owned by the fe-plan task, which replaces the body and keeps these props. */
export interface PlanBoardProps {
  plan: Plan
  catalog: Catalog | null
  /** false = read-only (shown after the ads are made) */
  editable: boolean
  /** When set, only this version's column is shown and the button reads "Redraw version N". */
  focusVersion?: number
  errors?: PlanError[]
  /** Every local edit; the parent keeps the draft. */
  onChange: (plan: Plan) => void
  /** "Make N ads" (whole plan) or "Redraw version N" (focusVersion). */
  onSubmit: () => void
  /** Leave focus mode without redrawing (only shown with focusVersion). */
  onCancel?: () => void
  submitting?: boolean
}

export function PlanBoard({ plan }: PlanBoardProps) {
  return <div className="plan-board-stub">Plan with {plan.versions.length} versions</div>
}
