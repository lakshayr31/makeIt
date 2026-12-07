import type { RedoFrom, RunRecord, VersionRecord } from './types'
import type { StepRef } from './format'

/** One version's result: image, brand check, editable status, tries and their actions (docs/v2/tdd.md §6.4).
 *  CONTRACT STUB — owned by the fe-results task, which replaces the body and keeps these props.
 *  The card shows the version's current try (format.currentAttempt); every action names the try it starts from. */
export interface VersionCardProps {
  run: RunRecord
  version: VersionRecord
  /** Open the inspector on one of this version's steps. */
  onOpenStep: (ref: StepRef) => void
  /** "New picture" (from 'picture') or "Redraw ad" (from 'compose', same picture), from try `basedOn`. */
  onRedo: (from: Extract<RedoFrom, 'picture' | 'compose'>, basedOn: number) => Promise<void>
  /** "Adjust": redraw try `basedOn` with one typed change. */
  onAdjust: (instruction: string, basedOn: number) => Promise<void>
  /** "Change choices": open this version's column (prefilled from try `basedOn`); the parent redraws on submit. */
  onChangePlan: (basedOn: number) => void
  /** "Use this one": make try n the one this version opens with. */
  onUse: (attempt: number) => Promise<void>
}

export function VersionCard({ version }: VersionCardProps) {
  return <div className="version-card-stub">Version {version.index + 1}</div>
}
