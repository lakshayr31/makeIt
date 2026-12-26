import { currentAttempt, fmtSecs, type StepRef } from './format'
import type { Attempt, Review, StepStatus, VersionRecord } from './types'

export const CORE_STEPS: readonly string[] = ['picture', 'compose', 'publish']

// Mirror the backend redo Conflict rule so a new try waits for all core work on this version.
export function isBusy(version: VersionRecord): boolean {
  return version.attempts.some((attempt) => attempt.steps.some((step) =>
    CORE_STEPS.includes(step.id) && (step.status === 'pending' || step.status === 'running'),
  ))
}

export function shownAttempt(version: VersionRecord, picked: number | null): Attempt | null {
  return version.attempts.find((attempt) => attempt.n === picked) ?? currentAttempt(version)
}

// A server change to the current try takes precedence over an earlier preview selection.
export function pickForCurrent(version: VersionRecord, pick: { currentWhenPicked: number; attempt: number } | null): number | null {
  return pick?.currentWhenPicked === version.current ? pick.attempt : null
}

export function triesLabel(version: VersionRecord, shown: Attempt): string {
  return `Tries (${shown.n} of ${version.attempts.length})`
}

export function tryHint(attempt: Attempt): string {
  const action = {
    compose: 'Redraw ad',
    picture: 'New picture',
    plan: attempt.n > 1 ? 'Change choices' : '',
    adjust: attempt.instruction ? `Adjust: ${attempt.instruction}` : 'Adjust',
  }[attempt.from_step]
  const status = { running: 'making', error: "couldn't make", done: '' }[attempt.status]
  return [`Try ${attempt.n}`, action, status].filter(Boolean).join(' · ')
}

export function canUse(version: VersionRecord, attempt: Attempt): boolean {
  return attempt.status === 'done' && attempt.n !== version.current
}

export function canNewPicture(attempt: Attempt): boolean {
  return attempt.plan.picture.source === 'generate'
}

export function canAdjust(attempt: Attempt): boolean {
  return attempt.image !== null
}

export function attemptError(attempt: Attempt): string | null {
  return attempt.steps.find((step) => step.status === 'error')?.error ?? null
}

// Redraw ad redraws from the plan (the picture is reused; a failed Adjust's instruction is not re-applied — Resume
// does that). A failed try with no picture to reuse makes a new one.
export function redrawFrom(attempt: Attempt): 'picture' | 'compose' {
  if (attempt.status === 'error' && !attempt.picture && canNewPicture(attempt) && attempt.from_step !== 'adjust') {
    return 'picture'
  }
  return 'compose'
}

export function brandCheck(review: Review | null) {
  if (!review) return null
  const issues = review.issues.length
  return {
    issues,
    issuesLabel: issues === 1 ? '1 issue' : `${issues} issues`,
    fixed: review.fixed.length,
    suggestions: review.suggestions.length,
    title: review.issues.join('\n'),
  }
}

export function editableLabel(attempt: Attempt): string {
  return attempt.layers === 'ready' ? 'Editable: ready' : 'Editable: not yet'
}

export function editableHint(attempt: Attempt): string | undefined {
  const step = attempt.steps.find((step) => step.id === 'layers')
  return step?.error || step?.detail || undefined
}

export function aspectRatio(size: string | null): string | undefined {
  const dimensions = size?.match(/^([1-9]\d*)x([1-9]\d*)$/)
  if (dimensions) return `${dimensions[1]} / ${dimensions[2]}`
}

export function stepChips(version: VersionRecord, attempt: Attempt) {
  return attempt.steps.map((step): { ref: StepRef; label: string; status: StepStatus; title: string } => ({
    ref: { kind: 'attempt', version: version.index, attempt: attempt.n, stepId: step.id },
    label: step.label,
    status: step.status,
    title: [step.error, step.detail, fmtSecs(step.secs)].filter(Boolean).join(' · '),
  }))
}
