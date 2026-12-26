import { describe, expect, it } from 'vitest'
import {
  addVersion,
  applyAssetPick,
  checkPlan,
  chooseBloom,
  errorsFor,
  filterItems,
  findItem,
  pickerSelection,
  removeListAsset,
  removeVersion,
  ROW_FIELDS,
  setCopy,
  setSlot,
  submitLabel,
  syncServerErrors,
  unplacedErrors,
  visiblePlanErrors,
} from './planEdit'
import { BLOOM_ROLES } from './types'
import type { Catalog, CatalogItem, Plan, PlanError, VersionPlan } from './types'

function asset(id: string, name: string, colours: CatalogItem['colours'] = null): CatalogItem {
  return { id, name, url: `/assets/${id}.png`, colours }
}

const referenceId = '01_f278900a-403a-4aee-a6b8-751f2f009a3f'
const bloom = asset('bloom-01', 'Peace Bloom', {
  blue: '/assets/blooms/01/blue.png',
  green: '/assets/blooms/01/green.png',
  lightblue: '/assets/blooms/01/lightblue.png',
  navy: '/assets/blooms/01/navy.png',
})
const catalog: Catalog = {
  backgrounds: [asset('background_template-01', 'blue corner wave')],
  blooms: [bloom],
  logos: [asset('logo-01', 'white xero wordmark (for navy or blue surfaces)')],
  illustrations: [asset('illustration-01', 'Vacation Booking Illustration')],
  product_ui: [asset('product_ui-01', 'Xero dashboard tablet'), asset('product_ui-02', 'Xero dashboard phone')],
  charms: [asset('charm-01', 'check charm'), asset('charm-02', 'star charm')],
  references: [asset(referenceId, 'Xero ad 1')],
}

function version(): VersionPlan {
  return {
    background_id: 'background_template-01',
    bloom: { asset_id: 'bloom-01', colour: 'green', role: BLOOM_ROLES[0] },
    logo_id: 'logo-01',
    picture: { source: 'illustration', asset_id: 'illustration-01', prompt: 'A desk', kind: 'object' },
    product_ui_ids: ['product_ui-01'],
    charm_ids: ['charm-01'],
    text: { headline: 'Find time for your business', body: 'Keep on top of your books', cta: 'Learn more' },
    why: 'The blue border makes the headline stand out',
  }
}

function draft(...versions: VersionPlan[]): Plan {
  return { versions, style_ad: referenceId, present: [], absent: [], questions: [], answers: null, why: '', notes: [] }
}

describe('version edits', () => {
  it('setSlot changes just the selected version and keeps the old plan intact', () => {
    const plan = draft(version(), version(), version())
    const text = { ...plan.versions[1].text, headline: 'A new headline' }
    const edited = setSlot(plan, 1, 'text', text)

    expect(edited).not.toBe(plan)
    expect(edited.versions).not.toBe(plan.versions)
    expect(edited.versions[0]).toBe(plan.versions[0])
    expect(edited.versions[1]).not.toBe(plan.versions[1])
    expect(edited.versions[1].text).toBe(text)
    expect(edited.versions[2]).toBe(plan.versions[2])
    expect(plan).toEqual(draft(version(), version(), version()))
  })

  it('copies the last version deeply and stops at four versions', () => {
    const first = version()
    const last = { ...version(), background_id: null }
    const plan = draft(first, last)
    const added = addVersion(plan)
    const copy = added.versions[2]

    expect(added.versions[0]).toBe(first)
    expect(added.versions[1]).toBe(last)
    expect(copy).toEqual(last)
    expect(copy).not.toBe(last)
    expect(copy.bloom).not.toBe(last.bloom)
    expect(copy.picture).not.toBe(last.picture)
    expect(copy.text).not.toBe(last.text)
    expect(copy.product_ui_ids).not.toBe(last.product_ui_ids)
    expect(copy.charm_ids).not.toBe(last.charm_ids)
    copy.text.headline = 'Only in the copy'
    copy.product_ui_ids.push('product_ui-02')
    expect(last.text.headline).toBe(version().text.headline)
    expect(last.product_ui_ids).toEqual(['product_ui-01'])
    const full = addVersion(added)
    expect(full.versions).toHaveLength(4)
    expect(addVersion(full)).toBe(full)
    const empty = draft()
    expect(addVersion(empty)).toBe(empty)
  })

  it('removes the selected version and keeps at least one', () => {
    const plan = draft(version(), version(), version())
    const two = removeVersion(plan, 1)
    expect(plan.versions).toHaveLength(3)
    expect(two.versions).toHaveLength(2)
    expect(two.versions[0]).toBe(plan.versions[0])
    expect(two.versions[1]).toBe(plan.versions[2])
    const one = removeVersion(two, 0)
    expect(one.versions).toHaveLength(1)
    expect(removeVersion(one, 0)).toBe(one)
  })

  it('preserves entered copy and maps blank optional copy to null', () => {
    const plan = draft(version())
    expect(setCopy(plan, 0, 'headline', '').versions[0].text).toEqual({ ...version().text, headline: '' })
    expect(setCopy(plan, 0, 'body', ' \n ').versions[0].text).toEqual({ ...version().text, body: null })
    expect(setCopy(plan, 0, 'cta', '').versions[0].text).toEqual({ ...version().text, cta: null })
    expect(setCopy(plan, 0, 'body', 'Line one\nLine two ').versions[0].text.body).toBe('Line one\nLine two ')
  })

  it('turns typed and pasted headline breaks into single spaces', () => {
    const plan = draft(version())
    const headline = 'Outgrown your\naccounting software? \r\n \r\n Try Xero.'
    expect(setCopy(plan, 0, 'headline', headline).versions[0].text.headline)
      .toBe('Outgrown your accounting software? Try Xero.')
  })
})

describe('plan errors', () => {
  const screenCount = { version: 1, field: 'product_ui_ids', message: 'At most 2 screens' }
  const screenId = { version: 1, field: 'product_ui_ids.1', message: 'Pick a screen' }
  const similarPrefix = { version: 1, field: 'product_ui_ids_extra', message: 'A new field' }
  const otherVersion = { version: 0, field: 'product_ui_ids.1', message: 'Pick a screen' }
  const style = { version: null, field: 'style_ad', message: 'Pick a look' }
  const text = { version: 1, field: 'text', message: 'Check the copy' }
  const bloomColour = { version: 1, field: 'bloom.colour', message: 'Pick a colour' }
  const errors = [screenCount, screenId, similarPrefix, otherVersion, style, text, bloomColour]

  it('matches entire fields and dotted descendants for the requested version', () => {
    expect(errorsFor(errors, 'product_ui_ids', 1)).toEqual([screenCount, screenId])
    expect(errorsFor(errors, 'bloom', 1)).toEqual([bloomColour])
    expect(errorsFor(errors, 'product_ui_ids', 0)).toEqual([otherVersion])
    expect(errorsFor(errors, 'style_ad', null)).toEqual([style])
    expect(errorsFor(errors, 'style_ad', 1)).toEqual([])
  })

  it('places errors by board row and preserves unmatched errors for the column header', () => {
    expect(Object.entries(ROW_FIELDS)).toEqual([
      ['Background', 'background_id'], ['Bloom', 'bloom'], ['Logo', 'logo_id'],
      ['Main picture', 'picture'], ['Product screens', 'product_ui_ids'], ['Charms', 'charm_ids'],
      ['Headline', 'text.headline'], ['Body', 'text.body'], ['Button', 'text.cta'],
    ])
    expect(unplacedErrors(errors, 1)).toEqual([similarPrefix, text])
    expect(unplacedErrors(errors, 0)).toEqual([])
  })

  it('merges client and server errors by version, field, and message before filtering to visible columns', () => {
    const plan = { ...draft(version(), version()), style_ad: 'missing' }
    const differentMessage = { ...style, message: 'Look is unavailable' }
    const hidden = { ...screenId, version: 2 }
    const server = [{ ...style }, differentMessage, otherVersion, screenId, hidden]
    expect(visiblePlanErrors(plan, catalog, server)).toEqual([style, differentMessage, otherVersion, screenId])
    expect(visiblePlanErrors(plan, catalog, server, 1)).toEqual([screenId])
    expect(visiblePlanErrors(plan, catalog, server, 0)).toEqual([otherVersion])
  })

  it('shows a server response until its plan changes and accepts a later response', () => {
    const plan = draft(version(), version())
    const edited = setSlot(plan, 1, 'logo_id', 'new-logo')
    const arrived = syncServerErrors(undefined, plan, errors)
    expect(arrived.active).toBe(errors)
    expect(syncServerErrors(arrived, plan, errors)).toBe(arrived)
    const expired = syncServerErrors(arrived, edited, errors)
    expect(expired.active).toEqual([])
    expect(syncServerErrors(expired, plan, errors).active).toEqual([])
    expect(syncServerErrors(expired, edited, [text]).active).toEqual([text])
    expect(syncServerErrors(arrived, plan, undefined).active).toEqual([])
  })
})

describe('checkPlan', () => {
  it('accepts the kit choices, optional slots, and inactive picture fields', () => {
    expect(checkPlan(draft(version()), catalog)).toEqual([])
    const optional: VersionPlan = {
      ...version(),
      background_id: null,
      bloom: null,
      picture: { source: 'none', asset_id: 'unknown', prompt: null, kind: 'photo' },
      product_ui_ids: [],
      charm_ids: [],
      text: { headline: 'A headline', body: null, cta: null },
    }
    const generate: VersionPlan = { ...optional, picture: { ...optional.picture, source: 'generate', prompt: 'A desk' } }
    expect(checkPlan({ ...draft(optional, generate), style_ad: null }, catalog)).toEqual([])
  })

  it.each([0, 5])('validates the version count (%s)', (count) => {
    expect(checkPlan(draft(...Array.from({ length: count }, version)), catalog)).toEqual([
      { version: null, field: 'versions', message: 'Keep 1 to 4 versions' },
    ])
  })

  it('validates the look against reference stems', () => {
    expect(checkPlan({ ...draft(version()), style_ad: 'logo-01' }, catalog)).toEqual([
      { version: null, field: 'style_ad', message: 'Pick a look' },
    ])
  })

  const cases: [string, Partial<VersionPlan>, string, string][] = [
    ['unknown background', { background_id: 'bad' }, 'background_id', 'Pick a background'],
    ['unknown bloom', { bloom: { asset_id: 'bad', colour: 'blue', role: BLOOM_ROLES[0] } }, 'bloom.asset_id', 'Pick a bloom'],
    ['missing bloom colour', { bloom: { asset_id: 'bloom-01', colour: 'pink', role: BLOOM_ROLES[0] } }, 'bloom.colour', 'Pick a colour'],
    ['inherited bloom colour', { bloom: { asset_id: 'bloom-01', colour: 'toString', role: BLOOM_ROLES[0] } }, 'bloom.colour', 'Pick a colour'],
    ['invalid bloom role', { bloom: { asset_id: 'bloom-01', colour: 'blue', role: 'bad' } }, 'bloom.role', 'Pick a role'],
    ['blank logo', { logo_id: '  ' }, 'logo_id', 'Pick a logo'],
    ['unknown logo', { logo_id: 'bad' }, 'logo_id', 'Pick a logo'],
    ['missing illustration', { picture: { ...version().picture, asset_id: null } }, 'picture.asset_id', 'Pick an illustration'],
    ['unknown illustration', { picture: { ...version().picture, asset_id: 'bad' } }, 'picture.asset_id', 'Pick an illustration'],
    ['blank picture prompt', { picture: { ...version().picture, source: 'generate', prompt: ' \n ' } }, 'picture.prompt', 'Describe the picture'],
    ['missing picture prompt', { picture: { ...version().picture, source: 'generate', prompt: null } }, 'picture.prompt', 'Describe the picture'],
    ['too many screens', { product_ui_ids: Array(3).fill('product_ui-01') }, 'product_ui_ids', 'At most 2 screens'],
    ['unknown screen', { product_ui_ids: ['product_ui-01', 'bad'] }, 'product_ui_ids.1', 'Pick a screen'],
    ['too many charms', { charm_ids: Array(4).fill('charm-01') }, 'charm_ids', 'At most 3 charms'],
    ['unknown charm', { charm_ids: ['charm-01', 'charm-01', 'bad'] }, 'charm_ids.2', 'Pick a charm'],
    ['blank headline', { text: { ...version().text, headline: ' \n ' } }, 'text.headline', 'Add a headline'],
  ]

  it.each(cases)('reports %s at the correct field in the second version', (_name, overrides, field, message) => {
    expect(checkPlan(draft(version(), { ...version(), ...overrides }), catalog)).toEqual([
      { version: 1, field, message },
    ])
  })

  it('skips membership checks until the catalog loads and still checks structure', () => {
    const unknown: VersionPlan = {
      ...version(),
      background_id: 'unknown',
      bloom: { asset_id: 'unknown', colour: 'missing', role: BLOOM_ROLES[0] },
      logo_id: 'unknown',
      picture: { ...version().picture, asset_id: 'unknown' },
      product_ui_ids: ['unknown'],
      charm_ids: ['unknown'],
    }
    const knownBloom = { ...unknown, bloom: { asset_id: 'bloom-01', colour: 'missing', role: BLOOM_ROLES[0] } }
    expect(checkPlan({ ...draft(unknown, knownBloom), style_ad: 'unknown' }, null)).toEqual([])

    const invalid: VersionPlan = {
      ...unknown,
      bloom: { asset_id: 'unknown', colour: 'missing', role: 'bad' },
      logo_id: '',
      picture: { ...unknown.picture, asset_id: null },
      product_ui_ids: Array(3).fill('unknown'),
      charm_ids: Array(4).fill('unknown'),
      text: { ...version().text, headline: '' },
    }
    const expected: PlanError[] = [
      { version: 0, field: 'bloom.role', message: 'Pick a role' },
      { version: 0, field: 'logo_id', message: 'Pick a logo' },
      { version: 0, field: 'picture.asset_id', message: 'Pick an illustration' },
      { version: 0, field: 'product_ui_ids', message: 'At most 2 screens' },
      { version: 0, field: 'charm_ids', message: 'At most 3 charms' },
      { version: 0, field: 'text.headline', message: 'Add a headline' },
      { version: 1, field: 'picture.prompt', message: 'Describe the picture' },
    ]
    const generate: VersionPlan = { ...unknown, picture: { ...unknown.picture, source: 'generate', prompt: '' } }
    expect(checkPlan(draft(invalid, generate), null)).toEqual(expected)
    expect(checkPlan(draft(), null)).toEqual([{ version: null, field: 'versions', message: 'Keep 1 to 4 versions' }])
  })
})

describe('asset picks', () => {
  it('finds only an item of the requested kind and searches by case-insensitive name', () => {
    expect(findItem(catalog, 'blooms', 'bloom-01')).toBe(bloom)
    expect(findItem(catalog, 'logos', 'bloom-01')).toBeUndefined()
    expect(findItem(catalog, 'blooms', null)).toBeUndefined()
    expect(findItem(null, 'blooms', 'bloom-01')).toBeUndefined()
    expect(filterItems(catalog.product_ui, ' TABLET ')).toEqual([catalog.product_ui[0]])
    expect(filterItems(catalog.product_ui, 'product_ui-01')).toEqual([])
    expect(filterItems(catalog.product_ui, '')).toEqual(catalog.product_ui)
  })

  it('uses explicit bloom colours, retains compatible colours, and defaults without a current bloom', () => {
    const current = { asset_id: 'bloom-02', colour: 'green', role: BLOOM_ROLES[1] }
    expect(chooseBloom(current, bloom, 'navy')).toEqual({ ...current, asset_id: bloom.id, colour: 'navy' })
    expect(chooseBloom(current, bloom)).toEqual({ ...current, asset_id: bloom.id })
    expect(chooseBloom({ ...current, colour: 'pink' }, bloom)).toEqual({ ...current, asset_id: bloom.id, colour: 'blue' })
    expect(chooseBloom(null, bloom)).toEqual({ asset_id: bloom.id, colour: 'blue', role: 'accent at an edge' })
    expect(chooseBloom(null, { ...bloom, colours: null })).toEqual({ asset_id: bloom.id, colour: '', role: 'accent at an edge' })
  })

  it('reads and updates the shared look without changing the versions', () => {
    const plan = draft(version())
    const target = { kind: 'references' } as const
    expect(pickerSelection(plan, target)).toEqual({ selected: referenceId })
    const edited = applyAssetPick(plan, target, asset('new-reference-stem', 'Xero ad 2'))
    expect(edited.style_ad).toBe('new-reference-stem')
    expect(edited.versions).toBe(plan.versions)
  })

  it('updates the selected single slot and preserves the other picture fields', () => {
    const plan = draft(version(), version())
    const changed = asset('other', 'Another piece')
    const picture = { kind: 'illustrations', version: 1 } as const
    const logo = { kind: 'logos', version: 1 } as const
    const background = { kind: 'backgrounds', version: 1 } as const
    const bloomTarget = { kind: 'blooms', version: 1 } as const
    expect(pickerSelection(plan, picture)).toEqual({ selected: 'illustration-01' })
    expect(pickerSelection(plan, logo)).toEqual({ selected: 'logo-01' })
    expect(pickerSelection(plan, background)).toEqual({ selected: 'background_template-01' })
    expect(pickerSelection(plan, bloomTarget)).toEqual({ selected: 'bloom-01', selectedColour: 'green' })
    expect(applyAssetPick(plan, picture, changed).versions[1].picture).toEqual({ ...version().picture, asset_id: changed.id })
    expect(applyAssetPick(plan, logo, changed).versions[1].logo_id).toBe(changed.id)
    expect(applyAssetPick(plan, background, changed).versions[1].background_id).toBe(changed.id)
    expect(applyAssetPick(plan, bloomTarget, bloom, 'navy').versions[1].bloom).toEqual({
      asset_id: bloom.id, colour: 'navy', role: BLOOM_ROLES[0],
    })
  })

  it('replaces or appends a screen or charm at its target index within the slot limit', () => {
    const plan = draft(version())
    const screen = { kind: 'product_ui', version: 0, index: 0 } as const
    const charm = { kind: 'charms', version: 0, index: 1 } as const
    const secondCharm = catalog.charms[1]
    expect(pickerSelection(plan, screen)).toEqual({ selected: 'product_ui-01' })
    expect(pickerSelection(plan, charm)).toEqual({ selected: null })
    expect(applyAssetPick(plan, screen, catalog.product_ui[1]).versions[0].product_ui_ids).toEqual(['product_ui-02'])
    const added = applyAssetPick(plan, charm, secondCharm)
    expect(added.versions[0].charm_ids).toEqual(['charm-01', 'charm-02'])
    expect(pickerSelection(added, charm)).toEqual({ selected: 'charm-02' })
    const full = setSlot(plan, 0, 'product_ui_ids', ['product_ui-01', 'product_ui-02'])
    expect(applyAssetPick(full, { ...screen, index: 2 }, catalog.product_ui[0])).toBe(full)
    expect(applyAssetPick(plan, { ...screen, index: 3 }, catalog.product_ui[0])).toBe(plan)
  })

  it('removes just the chosen instance of a screen or charm', () => {
    const plan = draft(version(), { ...version(), charm_ids: ['charm-01', 'charm-02', 'charm-01'] })
    const charm = { kind: 'charms', version: 1, index: 0 } as const
    const screen = { kind: 'product_ui', version: 0, index: 0 } as const
    const edited = removeListAsset(plan, charm)
    expect(edited.versions[1].charm_ids).toEqual(['charm-02', 'charm-01'])
    expect(edited.versions[0]).toBe(plan.versions[0])
    expect(plan.versions[1].charm_ids).toEqual(['charm-01', 'charm-02', 'charm-01'])
    expect(removeListAsset(plan, screen).versions[0].product_ui_ids).toEqual([])
    expect(removeListAsset(plan, { ...screen, index: 1 })).toBe(plan)
  })
})

it('labels one ad, multiple ads, and a focused version using its original number', () => {
  expect(submitLabel(1)).toBe('Make 1 ad')
  expect(submitLabel(3)).toBe('Make 3 ads')
  expect(submitLabel(3, 0)).toBe('Redraw version 1')
  expect(submitLabel(3, 2)).toBe('Redraw version 3')
})
