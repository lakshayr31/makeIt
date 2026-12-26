import { describe, expect, it } from 'vitest'
import { resolveStep } from './format'
import { focusDraft, isLive, runView, summaryPlan, type Stage } from './runView'
import { DEFAULT_SETTINGS, STOPPED, type Attempt, type ModelCall, type Plan, type RunRecord, type RunStatus, type StepRecord, type VersionPlan, type VersionRecord } from './types'

const now = 112_500

function step(overrides: Partial<StepRecord> = {}): StepRecord {
  return {
    id: 'compose', label: 'Compose', status: 'pending', started_at: null, secs: null,
    detail: '', error: null, calls: [], outputs: [], ...overrides,
  }
}

function call(cost: number | null): ModelCall {
  return {
    id: 'call', purpose: 'compose', step: 'compose', provider: 'replay', model: 'image',
    params: {}, inputs: [], outputs: [], started_at: 101, secs: 2, tokens_in: null,
    tokens_out: null, cost_usd: cost, error: null, replayed: true,
  }
}

function versionPlan(headline: string): VersionPlan {
  return {
    background_id: null, bloom: null, logo_id: 'logo-01',
    picture: { source: 'none', asset_id: null, prompt: null, kind: 'illustration' },
    product_ui_ids: [], charm_ids: [], text: { headline, body: null, cta: null }, why: '',
  }
}

function plan(...versions: VersionPlan[]): Plan {
  return { versions, style_ad: null, present: [], absent: [], questions: [], answers: null, why: '', notes: [] }
}

function attempt(n: number, overrides: Partial<Attempt> = {}): Attempt {
  return {
    n, from_step: 'plan', instruction: null, based_on: null, plan: versionPlan(`Try ${n}`),
    status: 'done', steps: [], picture: null, image: null, design_id: null, review: null,
    layers: 'pending', created_at: 102, ...overrides,
  }
}

function version(index: number, current: number, ...attempts: Attempt[]): VersionRecord {
  return { index, current, attempts }
}

function record(overrides: Partial<RunRecord> = {}): RunRecord {
  return {
    id: 'run', seq: 1, status: 'running', created_at: 100, updated_at: 106,
    settings: DEFAULT_SETTINGS, brief: '', size: null, steps: [], plan: null, versions: [], error: null,
    source: { name: 'source', url: '/source.png', kind: 'image', label: 'Source ad' }, ...overrides,
  }
}

describe('run stage', () => {
  it.each<[RunStatus, Stage, Stage]>([
    ['waiting_answers', 'questions', 'questions'], ['waiting_plan', 'plan', 'plan'],
    ['running', 'starting', 'results'], ['done', 'starting', 'results'],
  ])('shows %s as %s before versions and %s once versions exist', (status, before, after) => {
    expect(runView(record({ status }), now).stage).toBe(before)
    expect(runView(record({ status, versions: [version(0, 1, attempt(1))] }), now).stage).toBe(after)
  })

  it.each<RunStatus>(['error', 'interrupted'])('shows only the banner for %s without versions', (status) => {
    const view = runView(record({ status }), now)
    expect(view.stage).toBe('none')
    expect(view.banner).not.toBeNull()
  })

  it.each<RunStatus>(['error', 'interrupted'])('keeps results visible for %s with versions', (status) => {
    expect(runView(record({ status, versions: [version(0, 1, attempt(1))] }), now).stage).toBe('results')
  })
})

describe('run banner', () => {
  it('shows the stopped message and Resume when a run was interrupted', () => {
    expect(runView(record({ status: 'interrupted' }), now).banner).toEqual({
      kind: 'stopped', text: STOPPED, action: 'Resume',
    })
  })

  it('prefers the explicit run error and offers Retry run', () => {
    const steps = [step({ status: 'error', error: 'A step failed' })]
    expect(runView(record({ status: 'error', error: 'Run failed', steps }), now).banner).toEqual({
      kind: 'error', text: 'Run failed', action: 'Retry run',
    })
  })

  it('uses a failed run step before a failed try', () => {
    const failed = attempt(1, { status: 'error', steps: [step({ status: 'error', error: 'Compose failed' })] })
    const run = record({
      status: 'error', steps: [step({ status: 'error', error: 'Art direction failed' })],
      versions: [version(0, 1, failed)],
    })
    expect(runView(run, now).banner?.text).toBe('Art direction failed')
  })

  it('names the version whose current try failed and ignores an older failure', () => {
    const failed = attempt(1, { status: 'error', steps: [step({ status: 'error', error: 'Compose failed' })] })
    const run = record({ status: 'error', versions: [version(0, 2, failed, attempt(2)), version(1, 1, failed)] })
    expect(runView(run, now).banner).toEqual({ kind: 'error', text: 'Version 2: Compose failed', action: 'Retry run' })
  })

  it.each<RunStatus>(['done', 'running', 'waiting_answers', 'waiting_plan'])('has no banner for %s', (status) => {
    expect(runView(record({ status }), now).banner).toBeNull()
  })
})

describe('timeline', () => {
  it('puts run steps first and links current try steps by their version index and try number', () => {
    const running = step({ status: 'running', started_at: 110 })
    const run = record({
      steps: [step({ id: 'plan', label: 'Art direction', status: 'done' })],
      versions: [version(0, 2, attempt(1), attempt(2, { status: 'running', steps: [running] }))],
    })
    const [runGroup, tryGroup] = runView(run, now).groups
    expect(runGroup.title).toBeNull()
    expect(runGroup.rows[0]).toMatchObject({ label: 'Art direction', ref: { kind: 'run', stepId: 'plan' } })
    expect(tryGroup.title).toBe('Version 1 · try 2')
    expect(tryGroup.rows[0]).toMatchObject({
      label: 'Compose', status: 'running', secs: '2.5s', ref: { kind: 'attempt', version: 0, attempt: 2, stepId: 'compose' },
    })
    expect(resolveStep(run, tryGroup.rows[0].ref)).toBe(running)
  })

  it("names and links each version by its own index, not its place in the list", () => {
    const failed = attempt(1, { status: 'error', steps: [step({ status: 'error', error: 'Compose failed' })] })
    const original = plan(versionPlan('First draft'), versionPlan('Second draft'))
    const run = record({ status: 'error', plan: original, versions: [version(1, 1, failed)] })
    const view = runView(run, now)
    expect(view.banner?.text).toBe('Version 2: Compose failed')
    expect(view.groups[1].title).toBe('Version 2 · try 1')
    expect(view.groups[1].rows[0].ref).toEqual({ kind: 'attempt', version: 1, attempt: 1, stepId: 'compose' })
    expect(summaryPlan(run)?.versions).toEqual([original.versions[0], failed.plan])
  })

  it('keeps the cost, detail and visible error on a failed row', () => {
    const failed = step({ status: 'error', secs: 2, calls: [call(0.04), call(null)], detail: 'High detail', error: 'Image unavailable' })
    expect(runView(record({ steps: [failed] }), now).groups[0].rows[0]).toMatchObject({
      status: 'error', secs: '2.0s', cost: '$0.04', detail: 'High detail', error: 'Image unavailable',
    })
  })
})

describe('run totals', () => {
  it('uses wall time through now while even an older try has a running step', () => {
    const older = attempt(1, { steps: [step({ status: 'running', started_at: 106, calls: [call(0.04)] })] })
    const run = record({ versions: [version(0, 2, older, attempt(2))] })
    expect(isLive(run)).toBe(true)
    expect(runView(run, now)).toMatchObject({ title: 'Ad set · just now', live: true, totalTime: '13s', cost: 'est. $0.04' })
  })

  it('also counts a running run step as live', () => {
    expect(runView(record({ steps: [step({ status: 'running' })] }), now).live).toBe(true)
  })

  it('stops at the last update while only pending or finished steps remain', () => {
    const run = record({ steps: [step({ status: 'done', secs: 2 }), step()] })
    expect(isLive(run)).toBe(false)
    expect(runView(run, now)).toMatchObject({ live: false, totalTime: '6.0s', cost: '' })
  })
})

describe('summaryPlan', () => {
  it('uses every current try plan, including a try selected before the latest one', () => {
    const first = attempt(1, { plan: versionPlan('Selected older try') })
    const second = attempt(4, { plan: versionPlan('Selected newer try') })
    const original = plan(versionPlan('First draft'), versionPlan('Second draft'))
    const run = record({
      plan: original, versions: [version(0, 1, first, attempt(2)), version(1, 4, attempt(1), second)],
    })
    expect(summaryPlan(run)).toEqual({ ...original, versions: [first.plan, second.plan] })
    expect(original.versions[0].text.headline).toBe('First draft')
    expect(summaryPlan(record())).toBeNull()
  })
})

describe('focusDraft', () => {
  const original = plan(versionPlan('First draft'), versionPlan('Second draft'))
  const older = attempt(3, { plan: versionPlan('Older second version') })
  const versions = [version(0, 1, attempt(1)), version(1, 5, older, attempt(5))]

  it('uses the requested try number for its own column, even when another try is current', () => {
    const draft = focusDraft(record({ plan: original, versions }), 1, 3)
    expect(draft?.versions).toEqual([original.versions[0], older.plan])
    expect(original.versions[1].text.headline).toBe('Second draft')
  })

  it('returns null if the try, version or plan is missing', () => {
    const run = record({ plan: original, versions })
    expect(focusDraft(run, 1, 2)).toBeNull()
    expect(focusDraft(run, 2, 3)).toBeNull()
    expect(focusDraft(record({ versions }), 1, 3)).toBeNull()
  })
})
