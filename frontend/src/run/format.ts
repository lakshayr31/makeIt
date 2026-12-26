import type { Attempt, ModelCall, RunRecord, StepRecord, VersionRecord } from './types'

/** Which step a screen points at. Screens keep this, never a StepRecord copy, and look the step up
 *  in every new snapshot with resolveStep, so an open inspector follows the step as it runs. */
export type StepRef =
  | { kind: 'run'; stepId: string }
  | { kind: 'attempt'; version: number; attempt: number; stepId: string }

/** Small shared formatters for the run screens (numbers and short labels only). */

/** 0.4 → "0.4s", 72 → "1m 12s"; null → "". */
export function fmtSecs(secs: number | null | undefined): string {
  if (secs == null) return ''
  if (secs < 60) return `${secs < 10 ? secs.toFixed(1) : Math.round(secs)}s`
  return `${Math.floor(secs / 60)}m ${Math.round(secs % 60)}s`
}

/** 0.0412 → "$0.04"; tiny non-zero → "<$0.01"; null → "". Always an estimate. */
export function fmtCost(usd: number | null | undefined): string {
  if (usd == null) return ''
  if (usd > 0 && usd < 0.01) return '<$0.01'
  return `$${usd.toFixed(2)}`
}

/** Seconds a step has taken: final secs when finished, live elapsed while running. */
export function stepSecs(step: StepRecord, nowMs: number): number | null {
  if (step.secs != null) return step.secs
  if (step.status === 'running' && step.started_at != null) return Math.max(0, nowMs / 1000 - step.started_at)
  return null
}

/** Sum of the priced calls; null when none were priced. */
export function callsCost(calls: ModelCall[]): number | null {
  const priced = calls.filter((c) => c.cost_usd != null)
  return priced.length ? priced.reduce((sum, c) => sum + (c.cost_usd ?? 0), 0) : null
}

/** Every step of a run: run-level steps, then every attempt's steps. */
export function allSteps(run: RunRecord): StepRecord[] {
  return [...run.steps, ...run.versions.flatMap((v) => v.attempts.flatMap((a) => a.steps))]
}

/** Estimated cost of the whole run; null when nothing was priced. */
export function runCost(run: RunRecord): number | null {
  return callsCost(allSteps(run).flatMap((s) => s.calls))
}

/** The attempt a version opens with (falls back to the latest). */
export function currentAttempt(version: VersionRecord): Attempt | null {
  return version.attempts.find((a) => a.n === version.current) ?? version.attempts.at(-1) ?? null
}

/** The step a StepRef points at in this snapshot, or null when it no longer exists. */
export function resolveStep(run: RunRecord, ref: StepRef): StepRecord | null {
  if (ref.kind === 'run') return run.steps.find((s) => s.id === ref.stepId) ?? null
  const attempt = run.versions[ref.version]?.attempts.find((a) => a.n === ref.attempt)
  return attempt?.steps.find((s) => s.id === ref.stepId) ?? null
}

/** "Art direction" or "Version 2 · try 3 · Compose": the inspector title for a StepRef. */
export function stepTitle(run: RunRecord, ref: StepRef): string {
  const label = resolveStep(run, ref)?.label ?? ref.stepId
  return ref.kind === 'run' ? label : `Version ${ref.version + 1} · try ${ref.attempt} · ${label}`
}

/** Epoch seconds → "just now", "5 min ago", "3 h ago", else the date. */
export function fmtAgo(epochSecs: number, nowMs: number = Date.now()): string {
  const diff = nowMs / 1000 - epochSecs
  if (diff < 60) return 'just now'
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`
  return new Date(epochSecs * 1000).toLocaleDateString()
}
