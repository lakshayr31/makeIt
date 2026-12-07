import { BLOOM_ROLES, MAX_CHARMS, MAX_PRODUCT_UI, MAX_VERSIONS } from './types'
import type { AdText, BloomChoice, Catalog, CatalogItem, CatalogKind, Plan, PlanError, VersionPlan } from './types'

export const ROW_FIELDS = {
  Background: 'background_id',
  Bloom: 'bloom',
  Logo: 'logo_id',
  'Main picture': 'picture',
  'Product screens': 'product_ui_ids',
  Charms: 'charm_ids',
  Headline: 'text.headline',
  Body: 'text.body',
  Button: 'text.cta',
} as const

export function setSlot<K extends keyof VersionPlan>(plan: Plan, version: number, key: K, value: VersionPlan[K]): Plan {
  return {
    ...plan,
    versions: plan.versions.map((current, index) => index === version ? { ...current, [key]: value } : current),
  }
}

export function addVersion(plan: Plan): Plan {
  const last = plan.versions.at(-1)
  if (!last || plan.versions.length >= MAX_VERSIONS) return plan
  return { ...plan, versions: [...plan.versions, structuredClone(last)] }
}

export function removeVersion(plan: Plan, index: number): Plan {
  if (plan.versions.length <= 1 || !plan.versions[index]) return plan
  return { ...plan, versions: plan.versions.filter((_, version) => version !== index) }
}

export function setCopy(plan: Plan, version: number, field: keyof AdText, value: string): Plan {
  if (field === 'headline') {
    const headline = value.replace(/[ \t\r\n]+/g, (space) => /[\r\n]/.test(space) ? ' ' : space)
    return setSlot(plan, version, 'text', { ...plan.versions[version].text, headline })
  }
  return setSlot(plan, version, 'text', {
    ...plan.versions[version].text,
    [field]: value.trim() ? value : null,
  })
}

function matchesField(errorField: string, field: string): boolean {
  return errorField === field || errorField.startsWith(`${field}.`)
}

export function errorsFor(errors: PlanError[], field: string, version: number | null): PlanError[] {
  return errors.filter((error) => error.version === version && matchesField(error.field, field))
}

export function unplacedErrors(errors: PlanError[], version: number): PlanError[] {
  const fields = Object.values(ROW_FIELDS)
  return errors.filter((error) => error.version === version && !fields.some((field) => matchesField(error.field, field)))
}

type ServerErrorState = { plan: Plan; received?: PlanError[]; active: PlanError[] }

/** Server errors stay shown until the plan is edited or new errors arrive (a different `received` array, even one
 *  listing the same errors, replaces them). Returns `previous` itself when nothing changed, so callers can compare
 *  by identity. */
export function syncServerErrors(previous: ServerErrorState | undefined, plan: Plan, received?: PlanError[]): ServerErrorState {
  if (!previous || previous.received !== received) return { plan, received, active: received ?? [] }
  if (previous.plan !== plan) return { plan, received, active: [] }
  return previous
}

export function visiblePlanErrors(plan: Plan, catalog: Catalog | null, serverErrors: PlanError[], focusVersion?: number): PlanError[] {
  const seen = new Set<string>()
  return [...checkPlan(plan, catalog), ...serverErrors].filter((error) => {
    if (focusVersion !== undefined && error.version !== focusVersion) return false
    if (error.version !== null && !plan.versions[error.version]) return false
    const key = JSON.stringify([error.version, error.field, error.message])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function findItem(catalog: Catalog | null, kind: CatalogKind, id: string | null): CatalogItem | undefined {
  return catalog?.[kind].find((item) => item.id === id)
}

function missingId(catalog: Catalog | null, kind: CatalogKind, id: string | null): boolean {
  return catalog !== null && id !== null && !findItem(catalog, kind, id)
}

export function checkPlan(plan: Plan, catalog: Catalog | null): PlanError[] {
  const errors: PlanError[] = []
  if (!plan.versions.length || plan.versions.length > MAX_VERSIONS) {
    errors.push({ version: null, field: 'versions', message: `Keep 1 to ${MAX_VERSIONS} versions` })
  }
  if (missingId(catalog, 'references', plan.style_ad)) {
    errors.push({ version: null, field: 'style_ad', message: 'Pick a look' })
  }
  plan.versions.forEach((choice, version) => checkVersion(choice, version, catalog, errors))
  return errors
}

function checkVersion(choice: VersionPlan, version: number, catalog: Catalog | null, errors: PlanError[]) {
  const report = (field: string, message: string) => { errors.push({ version, field, message }) }
  if (missingId(catalog, 'backgrounds', choice.background_id)) report('background_id', 'Pick a background')
  if (choice.bloom) {
    const { asset_id, colour, role } = choice.bloom
    const bloom = findItem(catalog, 'blooms', asset_id)
    if (catalog && !bloom) report('bloom.asset_id', 'Pick a bloom')
    if (bloom && !Object.hasOwn(bloom.colours ?? {}, colour)) report('bloom.colour', 'Pick a colour')
    if (!BLOOM_ROLES.some((allowed) => allowed === role)) report('bloom.role', 'Pick a role')
  }
  if (!choice.logo_id.trim() || missingId(catalog, 'logos', choice.logo_id)) report('logo_id', 'Pick a logo')

  const picture = choice.picture
  if (picture.source === 'illustration' && (!picture.asset_id?.trim() || missingId(catalog, 'illustrations', picture.asset_id))) {
    report('picture.asset_id', 'Pick an illustration')
  }
  if (picture.source === 'generate' && !picture.prompt?.trim()) report('picture.prompt', 'Describe the picture')

  if (choice.product_ui_ids.length > MAX_PRODUCT_UI) report('product_ui_ids', `At most ${MAX_PRODUCT_UI} screens`)
  choice.product_ui_ids.forEach((id, index) => {
    if (missingId(catalog, 'product_ui', id)) report(`product_ui_ids.${index}`, 'Pick a screen')
  })
  if (choice.charm_ids.length > MAX_CHARMS) report('charm_ids', `At most ${MAX_CHARMS} charms`)
  choice.charm_ids.forEach((id, index) => {
    if (missingId(catalog, 'charms', id)) report(`charm_ids.${index}`, 'Pick a charm')
  })
  if (!choice.text.headline.trim()) report('text.headline', 'Add a headline')
}

// A newly picked bloom sits as an accent at an edge until the role is changed.
const DEFAULT_BLOOM_ROLE: string = BLOOM_ROLES[2]

export function chooseBloom(current: BloomChoice | null, item: CatalogItem, colour?: string): BloomChoice {
  const colours = item.colours ?? {}
  const compatibleColour = current && Object.hasOwn(colours, current.colour) ? current.colour : undefined
  return {
    asset_id: item.id,
    colour: colour ?? compatibleColour ?? Object.keys(colours)[0] ?? '',
    role: current?.role ?? DEFAULT_BLOOM_ROLE,
  }
}

export function submitLabel(versionCount: number, focusVersion?: number): string {
  if (focusVersion !== undefined) return `Redraw version ${focusVersion + 1}`
  return `Make ${versionCount} ${versionCount === 1 ? 'ad' : 'ads'}`
}

export function filterItems(items: CatalogItem[], query: string): CatalogItem[] {
  const term = query.trim().toLowerCase()
  return items.filter((item) => item.name.toLowerCase().includes(term))
}

export type PickerTarget =
  | { kind: 'references' }
  | { kind: 'backgrounds' | 'blooms' | 'logos' | 'illustrations'; version: number }
  | ListAssetTarget

type ListAssetTarget = { kind: 'product_ui' | 'charms'; version: number; index: number }

const LIST_FIELDS = { product_ui: 'product_ui_ids', charms: 'charm_ids' } as const

export function removeListAsset(plan: Plan, { kind, version, index }: ListAssetTarget): Plan {
  const field = LIST_FIELDS[kind]
  const ids = plan.versions[version]?.[field]
  if (!ids || !Object.hasOwn(ids, index)) return plan
  return setSlot(plan, version, field, ids.filter((_, position) => position !== index))
}

export function pickerSelection(plan: Plan, target: PickerTarget): { selected: string | null; selectedColour?: string } {
  if (target.kind === 'references') return { selected: plan.style_ad }
  const version = plan.versions[target.version]
  if (!version) return { selected: null }
  switch (target.kind) {
    case 'backgrounds': return { selected: version.background_id }
    case 'blooms': return { selected: version.bloom?.asset_id ?? null, selectedColour: version.bloom?.colour }
    case 'logos': return { selected: version.logo_id }
    case 'illustrations': return { selected: version.picture.asset_id }
    case 'product_ui':
    case 'charms': return { selected: version[LIST_FIELDS[target.kind]][target.index] ?? null }
  }
}

export function applyAssetPick(plan: Plan, target: PickerTarget, item: CatalogItem, colour?: string): Plan {
  if (target.kind === 'references') return { ...plan, style_ad: item.id }
  const { version } = target
  const choice = plan.versions[version]
  if (!choice) return plan
  switch (target.kind) {
    case 'backgrounds': return setSlot(plan, version, 'background_id', item.id)
    case 'blooms': return setSlot(plan, version, 'bloom', chooseBloom(choice.bloom, item, colour))
    case 'logos': return setSlot(plan, version, 'logo_id', item.id)
    case 'illustrations': return setSlot(plan, version, 'picture', { ...choice.picture, asset_id: item.id })
    case 'product_ui':
    case 'charms': {
      const screens = target.kind === 'product_ui'
      const key = LIST_FIELDS[target.kind]
      const ids = [...choice[key]]
      if (target.index < 0 || target.index > ids.length) return plan
      if (target.index === ids.length && ids.length >= (screens ? MAX_PRODUCT_UI : MAX_CHARMS)) return plan
      ids[target.index] = item.id
      return setSlot(plan, version, key, ids)
    }
  }
}
