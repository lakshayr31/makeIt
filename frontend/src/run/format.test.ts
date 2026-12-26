import { describe, expect, it } from 'vitest'
import { fmtAgo, fmtCost, fmtSecs, resolveStep, stepSecs, stepTitle } from './format'
import type { StepRecord } from './types'

const step = (over: Partial<StepRecord>): StepRecord => ({
  id: 'compose', label: 'Compose', status: 'pending', started_at: null, secs: null,
  detail: '', error: null, calls: [], outputs: [], ...over,
})

describe('format', () => {
  it('formats seconds and cost as short labels', () => {
    expect(fmtSecs(0.42)).toBe('0.4s')
    expect(fmtSecs(72)).toBe('1m 12s')
    expect(fmtSecs(null)).toBe('')
    expect(fmtCost(0.0412)).toBe('$0.04')
    expect(fmtCost(0.004)).toBe('<$0.01')
  })

  it('counts a running step live and a finished one from its record', () => {
    expect(stepSecs(step({ status: 'running', started_at: 100 }), 112_000)).toBe(12)
    expect(stepSecs(step({ status: 'done', secs: 3.5, started_at: 100 }), 999_000)).toBe(3.5)
  })
})

describe('step refs', () => {
  const attempt = (n: number, status: StepRecord['status']) => ({
    n, from_step: 'plan' as const, instruction: null, based_on: null, status: 'running' as const,
    plan: {} as never, steps: [step({ id: 'compose', status })], picture: null, image: null,
    design_id: null, review: null, layers: 'pending' as const, created_at: 0,
  })
  const run = {
    steps: [step({ id: 'plan', label: 'Art direction', status: 'done' })],
    versions: [{ index: 0, current: 2, attempts: [attempt(1, 'done'), attempt(2, 'running')] }],
  } as unknown as import('./types').RunRecord

  it('finds a try step by version, try and id, so a new snapshot is followed', () => {
    expect(resolveStep(run, { kind: 'attempt', version: 0, attempt: 2, stepId: 'compose' })?.status).toBe('running')
    expect(resolveStep(run, { kind: 'attempt', version: 0, attempt: 1, stepId: 'compose' })?.status).toBe('done')
    expect(resolveStep(run, { kind: 'attempt', version: 3, attempt: 1, stepId: 'compose' })).toBeNull()
    expect(stepTitle(run, { kind: 'run', stepId: 'plan' })).toBe('Art direction')
    expect(stepTitle(run, { kind: 'attempt', version: 0, attempt: 2, stepId: 'compose' })).toBe('Version 1 · try 2 · Compose')
  })

  it('says how long ago in short labels', () => {
    expect(fmtAgo(1000, 1030_000)).toBe('just now')
    expect(fmtAgo(1000, 1000_000 + 5 * 60_000)).toBe('5 min ago')
    expect(fmtAgo(1000, 1000_000 + 3 * 3600_000)).toBe('3 h ago')
  })
})
