import { allSteps, callsCost, currentAttempt, fmtAgo, fmtCost, fmtSecs, runCost, stepSecs, type StepRef } from './format'
import { STOPPED, type Plan, type RunRecord, type StepRecord, type StepStatus } from './types'

export type Stage = 'starting' | 'questions' | 'plan' | 'results' | 'none'
export type Banner =
  | { kind: 'error'; text: string; action: 'Retry run' }
  | { kind: 'stopped'; text: string; action: 'Resume' }

export interface TimelineRow {
  ref: StepRef
  label: string
  status: StepStatus
  secs: string
  cost: string
  detail: string
  error: string | null
}

export interface TimelineGroup {
  title: string | null
  rows: TimelineRow[]
}

export interface RunView {
  stage: Stage
  banner: Banner | null
  groups: TimelineGroup[]
  title: string
  totalTime: string
  cost: string
  live: boolean
}

function stageFor(run: RunRecord): Stage {
  if (run.status === 'waiting_answers') return 'questions'
  if (run.status === 'waiting_plan') return 'plan'
  if (run.versions.length) return 'results'
  if (run.status === 'error' || run.status === 'interrupted') return 'none'
  return 'starting'
}

function failureMessage(run: RunRecord): string {
  const runError = run.error ?? run.steps.find((step) => step.status === 'error')?.error
  if (runError != null) return runError

  for (const [index, version] of run.versions.entries()) {
    const attempt = currentAttempt(version)
    if (attempt?.status !== 'error') continue
    const error = attempt.steps.find((step) => step.status === 'error')?.error
    if (error != null) return `Version ${index + 1}: ${error}`
    break
  }
  return 'Could not finish the ad set.'
}

function bannerFor(run: RunRecord): Banner | null {
  if (run.status === 'interrupted') return { kind: 'stopped', text: run.error ?? STOPPED, action: 'Resume' }
  if (run.status === 'error') return { kind: 'error', text: failureMessage(run), action: 'Retry run' }
  return null
}

function timelineRow(step: StepRecord, ref: StepRef, nowMs: number): TimelineRow {
  return {
    ref, label: step.label, status: step.status,
    secs: fmtSecs(stepSecs(step, nowMs)), cost: fmtCost(callsCost(step.calls)),
    detail: step.detail, error: step.error,
  }
}

function timelineGroups(run: RunRecord, nowMs: number): TimelineGroup[] {
  const runGroup = {
    title: null,
    rows: run.steps.map((step) => timelineRow(step, { kind: 'run', stepId: step.id }, nowMs)),
  }
  const versions = run.versions.map((version, index) => {
    const attempt = currentAttempt(version)
    return {
      title: `Version ${index + 1} · try ${attempt?.n ?? version.current}`,
      rows: attempt?.steps.map((step) => timelineRow(step, {
        kind: 'attempt', version: index, attempt: attempt.n, stepId: step.id,
      }, nowMs)) ?? [],
    }
  })
  return [runGroup, ...versions]
}

export function isLive(run: RunRecord): boolean {
  return allSteps(run).some((step) => step.status === 'running')
}

export function runView(run: RunRecord, nowMs: number): RunView {
  const live = isLive(run)
  const cost = fmtCost(runCost(run))
  // Total time is wall-clock elapsed from creation to the last update, or to now while a step is running.
  const elapsed = (live ? nowMs / 1000 : run.updated_at) - run.created_at
  return {
    stage: stageFor(run), banner: bannerFor(run), groups: timelineGroups(run, nowMs),
    title: `Ad set · ${fmtAgo(run.created_at, nowMs)}`, totalTime: fmtSecs(Math.max(0, elapsed)),
    cost: cost ? `est. ${cost}` : '', live,
  }
}

export function summaryPlan(run: RunRecord): Plan | null {
  if (!run.plan) return null
  const versions = [...run.plan.versions]
  run.versions.forEach((version, index) => {
    const attempt = currentAttempt(version)
    if (attempt) versions[index] = attempt.plan
  })
  return { ...run.plan, versions }
}

export function focusDraft(run: RunRecord, version: number, basedOn: number): Plan | null {
  const attempt = run.versions[version]?.attempts.find((attempt) => attempt.n === basedOn)
  if (!run.plan || !attempt) return null
  const versions = [...run.plan.versions]
  versions[version] = attempt.plan
  return { ...run.plan, versions }
}
