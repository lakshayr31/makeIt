import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import {
  aspectRatio, attemptError, brandCheck, canAdjust, canNewPicture, canUse, editableHint,
  editableLabel, isBusy, pickForCurrent, redrawFrom, shownAttempt, stepChips, triesLabel, tryHint,
} from './cardView'
import { StepInspector } from './StepInspector'
import { VersionCard } from './VersionCard'
import { DEFAULT_SETTINGS } from './types'
import type { Artifact, Attempt, ModelCall, RunRecord, StepRecord, VersionRecord } from './types'

const image: Artifact = { name: 'ad.png', url: '/generated/ad.png', kind: 'image', label: 'Ad' }

function step(id: string, overrides: Partial<StepRecord> = {}): StepRecord {
  return { id, label: id, status: 'done', started_at: null, secs: null, detail: '', error: null, calls: [], outputs: [], ...overrides }
}

function call(id: string, overrides: Partial<ModelCall> = {}): ModelCall {
  return {
    id, purpose: 'compose', step: 'compose', provider: 'replay', model: 'image-model', params: {},
    inputs: [], outputs: [], started_at: 0, secs: 1, tokens_in: null, tokens_out: null,
    cost_usd: null, error: null, replayed: false, ...overrides,
  }
}

function attempt(n: number, overrides: Partial<Attempt> = {}): Attempt {
  return {
    n, from_step: 'plan', instruction: null, based_on: null, status: 'done', steps: [], picture: null,
    image: null, design_id: null, review: null, layers: 'pending', created_at: 0,
    plan: {
      background_id: null, bloom: null, logo_id: 'logo-01',
      picture: { source: 'generate', asset_id: null, prompt: null, kind: 'photo' },
      product_ui_ids: [], charm_ids: [], text: { headline: '', body: null, cta: null }, why: '',
    },
    ...overrides,
  }
}

function version(current: number, ...attempts: Attempt[]): VersionRecord {
  return { index: 0, current, attempts }
}

function run(overrides: Partial<RunRecord> = {}): RunRecord {
  return {
    id: 'test-run', seq: 0, created_at: 0, updated_at: 0, status: 'running', settings: DEFAULT_SETTINGS,
    brief: '', source: image, size: '1024x1536', steps: [], plan: null, versions: [], error: null,
    ...overrides,
  }
}

function renderCard(record: VersionRecord): string {
  return renderToStaticMarkup(createElement(VersionCard, {
    run: run({ versions: [record] }), version: record, onOpenStep: () => {}, onRedo: async () => {},
    onAdjust: async () => {}, onChangePlan: () => {}, onUse: async () => {},
  }))
}

function renderInspector(record: RunRecord): string {
  return renderToStaticMarkup(createElement(StepInspector, {
    run: record, stepRef: { kind: 'run', stepId: 'plan' }, onClose: () => {},
  }))
}

describe('version card', () => {
  it('shows the current try by default and a picked try when one is chosen', () => {
    const first = attempt(1)
    const second = attempt(2)
    const record = version(2, first, second)
    expect(shownAttempt(record, null)).toBe(second)
    expect(shownAttempt(record, 1)).toBe(first)
    expect(shownAttempt(record, 9)).toBe(second)
    expect(shownAttempt(version(9, first, second), null)).toBe(second)
    expect(shownAttempt(version(1), null)).toBeNull()
  })

  it('drops the pick once current moves to a new try', () => {
    const first = attempt(1)
    const second = attempt(2)
    const third = attempt(3, { status: 'running' })
    const pick = { currentWhenPicked: 2, attempt: 1 }
    const previous = version(2, first, second)
    const updated = version(3, first, second, third)
    expect(shownAttempt(previous, pickForCurrent(previous, pick))).toBe(first)
    expect(pickForCurrent(updated, pick)).toBeNull()
    expect(shownAttempt(updated, pickForCurrent(updated, pick))).toBe(third)
  })

  it('labels tries k of m and hints how each try was made', () => {
    const tries = [
      attempt(1), attempt(2, { from_step: 'compose' }), attempt(3, { from_step: 'picture', status: 'running' }),
      attempt(4, { status: 'error' }), attempt(5, { from_step: 'adjust', instruction: 'Change the headline' }),
    ]
    const record = version(5, ...tries)
    expect(triesLabel(record, tries[1])).toBe('Tries (2 of 5)')
    expect(tries.map(tryHint)).toEqual([
      'Try 1', 'Try 2 · Redraw ad', 'Try 3 · New picture · making',
      "Try 4 · Change choices · couldn't make", 'Try 5 · Adjust: Change the headline',
    ])
  })

  it('is busy while a core step is pending or running, not for trailing steps', () => {
    const finished = attempt(2, { steps: [step('review', { status: 'pending' }), step('layers', { status: 'running' })] })
    expect(isBusy(version(2, finished))).toBe(false)
    for (const id of ['picture', 'compose', 'publish']) {
      for (const status of ['pending', 'running'] as const) {
        const earlier = attempt(1, { steps: [step(id, { status })] })
        expect(isBusy(version(2, earlier, finished))).toBe(true)
      }
    }
    expect(isBusy(version(1, attempt(1, { steps: [step('compose', { status: 'error' })] })))).toBe(false)
  })

  it('offers Use this one only for a done try that is not current', () => {
    const tries = [attempt(1), attempt(2), attempt(3, { status: 'error' }), attempt(4, { status: 'running' })]
    const record = version(2, ...tries)
    expect(tries.map((item) => canUse(record, item))).toEqual([true, false, false, false])
  })

  it('offers New picture only for generated pictures and Adjust only with a finished image', () => {
    const generating = attempt(1, { picture: image })
    expect(canNewPicture(generating)).toBe(true)
    expect(canAdjust(generating)).toBe(false)
    for (const source of ['none', 'illustration'] as const) {
      const plan = { ...generating.plan, picture: { ...generating.plan.picture, source } }
      const finished = attempt(2, { plan, image })
      expect(canNewPicture(finished)).toBe(false)
      expect(canAdjust(finished)).toBe(true)
    }
  })

  it('reports the failed step error and redraws from picture only when there is no picture to reuse', () => {
    const failed = attempt(1, {
      status: 'error', steps: [step('picture', { status: 'error', error: 'Picture failed' }), step('compose', { status: 'error', error: 'Compose failed' })],
    })
    const noPicturePlan = { ...failed.plan, picture: { ...failed.plan.picture, source: 'none' as const } }
    expect(attemptError(failed)).toBe('Picture failed')
    expect(attemptError(attempt(2))).toBeNull()
    expect(redrawFrom(failed)).toBe('picture')
    expect(redrawFrom({ ...failed, picture: image })).toBe('compose')
    expect(redrawFrom({ ...failed, from_step: 'adjust' })).toBe('compose')
    expect(redrawFrom({ ...failed, plan: noPicturePlan })).toBe('compose')
    expect(redrawFrom({ ...failed, status: 'done' })).toBe('compose')
  })

  it('counts brand-check issues and says Editable ready only when layers are ready', () => {
    expect(brandCheck(null)).toBeNull()
    expect(brandCheck({ issues: ['Logo too close', 'Text clipped'], fixed: ['Contrast'], suggestions: ['Use larger type'] })).toEqual({
      issues: 2, issuesLabel: '2 issues', fixed: 1, suggestions: 1, title: 'Logo too close\nText clipped',
    })
    const ready = attempt(1, { layers: 'ready', steps: [step('layers', { detail: '3 layers' })] })
    const failed = attempt(2, { layers: 'failed', steps: [step('layers', { status: 'error', error: 'Could not split' })] })
    expect(editableLabel(ready)).toBe('Editable: ready')
    expect(editableLabel(failed)).toBe('Editable: not yet')
    expect(editableLabel(attempt(3))).toBe('Editable: not yet')
    expect(editableHint(ready)).toBe('3 layers')
    expect(editableHint(failed)).toBe('Could not split')
  })

  it('sizes placeholders and identifies steps in their own try', () => {
    expect(aspectRatio('1024x1536')).toBe('1024 / 1536')
    for (const size of [null, 'auto', '1024x0', '1024x1536x2', '1024x1536 ']) {
      expect(aspectRatio(size)).toBeUndefined()
    }
    const shown = attempt(2, { steps: [
      step('compose', { label: 'Compose', status: 'error', detail: 'Redraw', error: 'Timed out', secs: 4 }),
      step('publish', { label: 'Save design', status: 'skipped' }),
    ] })
    expect(stepChips({ ...version(2, shown), index: 3 }, shown)).toEqual([
      { ref: { kind: 'attempt', version: 3, attempt: 2, stepId: 'compose' }, label: 'Compose', status: 'error', title: 'Timed out · Redraw · 4.0s' },
      { ref: { kind: 'attempt', version: 3, attempt: 2, stepId: 'publish' }, label: 'Save design', status: 'skipped', title: '' },
    ])
  })

  it('renders the version card while making, on error and when done', () => {
    const making = renderCard(version(1, attempt(1, {
      status: 'running', steps: [step('picture', { status: 'running', label: 'Main picture' })],
    })))
    expect(making).toContain('aspect-ratio:1024 / 1536')
    expect(making).toContain('spin')
    expect(making).toContain('Main picture')
    expect(making).toMatch(/<button[^>]+disabled=""[^>]*>Redraw ad<\/button>/)
    expect(renderCard(version(1))).toContain('aspect-ratio:1024 / 1536')

    const earlier = attempt(1, { image })
    const failed = renderCard(version(2, earlier, attempt(2, {
      status: 'error', steps: [step('compose', { status: 'error', error: 'Image service timed out' })],
    })))
    expect(failed).toContain('Couldn&#x27;t make this version')
    expect(failed).toContain('Image service timed out')
    expect(failed).toMatch(/<button[^>]*>Redraw ad<\/button>/)
    expect(failed).toContain('Tries (2 of 2)')

    const finished = renderCard(version(2, earlier, attempt(2, {
      image, design_id: 'd-run-test-v1-a2', layers: 'ready',
      review: { issues: ['Logo too close'], fixed: ['Text clipped'], suggestions: [] },
    })))
    expect(finished).toMatch(/<img[^>]+src="\/generated\/ad.png"/)
    expect(finished).toContain('Tries (2 of 2)')
    expect(finished).toContain('Editable: ready')
    expect(finished).toContain('href="#/design/d-run-test-v1-a2"')
    expect(finished).toContain('Open in editor')
    expect(finished).toContain('title="Logo too close"')
    expect(finished).toContain('>1 issue</span>')
    expect(finished).toContain('1 fixed')

    const clean = renderCard(version(1, attempt(1, { review: { issues: [], fixed: [], suggestions: [] } })))
    expect(clean).toContain('class="vc-review" title="Brand check"')
  })
})

describe('step inspector', () => {
  it('renders the inspector empty state, its calls and a call error', () => {
    expect(renderInspector(run())).toContain('Not started')
    expect(renderInspector(run({ steps: [step('plan', { status: 'pending' })] }))).toContain('Not started')
    expect(renderInspector(run({ steps: [step('plan', { status: 'skipped', detail: 'not recorded' })] }))).toContain('not recorded')

    const prompt: Artifact = { name: 'prompt.txt', url: '/generated/prompt.txt', kind: 'text', label: 'Compose prompt' }
    const request: Artifact = { name: 'request.json', url: '/generated/request.json', kind: 'json', label: 'Model request' }
    const reply: Artifact = { name: 'reply.json', url: '/generated/reply.json', kind: 'json', label: 'Model reply' }
    const plan: Artifact = { name: 'plan.json', url: '/generated/plan.json', kind: 'json', label: 'Saved plan' }
    const html = renderInspector(run({ steps: [step('plan', {
      status: 'error', error: 'Could not finish this step', secs: 6, outputs: [image, plan],
      calls: [
        call('one', { purpose: 'plan.background', model: 'first-model' }),
        call('two', {
          purpose: 'plan.highlights', model: 'text-model', secs: 5, error: 'Could not read the ad', replayed: true,
          params: { quality: 'standard' }, inputs: [image, prompt, request], outputs: [reply],
          tokens_in: 0, tokens_out: 12, cost_usd: 0.04,
        }),
      ],
    })] }))
    const details = /<details class="si-dev">([\s\S]*?)<\/details>/g
    const summary = '<summary>Details for developers</summary>'
    const blocks = [...html.matchAll(details)].map(([, content]) => content)
    expect(blocks).toHaveLength(2)
    expect(blocks[0].startsWith(summary)).toBe(true)
    expect(blocks[0]).toContain('<span class="si-param" title="quality: standard">quality: standard</span>')
    expect(blocks[0]).toContain('in 0 · out 12')
    expect(blocks[0]).toContain('Model request')
    expect(blocks[0]).toContain('Model reply')
    expect(blocks[1]).toContain(summary)
    expect(blocks[1]).toContain('Saved plan')

    const main = html.replace(details, '')
    expect(main).toContain('plan.background · first-model · 1.0s')
    expect(main).toContain('plan.highlights · text-model · 5.0s')
    expect(main).toContain('replay · text-model')
    expect(main).toContain('replayed')
    expect(main).toContain('est. $0.04')
    expect(main).toContain('Could not finish this step')
    expect(main).toContain('Could not read the ad')
    expect(main).toContain('<h3>Inputs</h3>')
    expect(main).toContain('Compose prompt')
    expect(main).not.toContain('<h3>Output</h3>')
    expect(main).not.toMatch(/quality: standard|in 0 · out 12|Model request|Model reply|Saved plan/)
    expect(main).toContain('Step outputs')
    expect(main).toMatch(/href="\/generated\/ad.png" target="_blank"/)

    const noArtifacts = renderInspector(run({ steps: [step('plan', { calls: [call('one')] })] }))
    expect(noArtifacts).not.toContain('<h3>Inputs</h3>')
    expect(noArtifacts).not.toContain('<h3>Output</h3>')
    expect(noArtifacts).not.toContain('Details for developers')
  })
})
