import { useEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { Loader2 } from 'lucide-react'
import { getCatalog } from './api'
import { AssetPicker, AssetPreview, ColourSwatches } from './AssetPicker'
import {
  addVersion, applyAssetPick, errorsFor, findItem, pickerSelection, removeListAsset, removeVersion, ROW_FIELDS,
  setCopy, setSlot, submitLabel, syncServerErrors, unplacedErrors, visiblePlanErrors,
} from './planEdit'
import type { PickerTarget } from './planEdit'
import { BLOOM_ROLES, MAX_CHARMS, MAX_PRODUCT_UI, MAX_VERSIONS } from './types'
import type { AdText, BloomChoice, Catalog, CatalogItem, CatalogKind, PictureChoice, Plan, PlanError, VersionPlan } from './types'
import './plan.css'

/** The plan as a board: one column per version, one row per choice (docs/v2/tdd.md §6.2). */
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

const ROWS = Object.keys(ROW_FIELDS) as (keyof typeof ROW_FIELDS)[]
const LAYOUT_ROWS = ['Background', 'Bloom', 'Logo']

function useCatalog(provided: Catalog | null) {
  const [loaded, setLoaded] = useState<Catalog | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const request = useRef<Promise<Catalog> | null>(null)

  useEffect(() => {
    if (provided || loaded || loadError !== null) return
    let active = true
    // Reuse the pending request when React repeats effect setup in development.
    request.current ??= getCatalog()
    void request.current.then(
      (catalog) => { if (active) setLoaded(catalog) },
      (error: unknown) => {
        if (active) setLoadError(error instanceof Error ? error.message || 'Request failed' : 'Request failed')
      },
    )
    return () => { active = false }
  }, [provided, loaded, loadError])

  function retry() {
    request.current = null
    setLoadError(null)
  }

  return { catalog: provided ?? loaded, loadError: provided ? null : loadError, retry }
}

export function PlanBoard({
  plan, catalog: providedCatalog, editable, focusVersion, errors, onChange, onSubmit, onCancel, submitting,
}: PlanBoardProps) {
  const { catalog, loadError, retry } = useCatalog(providedCatalog)
  const [picker, setPicker] = useState<PickerTarget | null>(null)
  const [serverErrors, setServerErrors] = useState(() => syncServerErrors(undefined, plan, errors))
  const nextServerErrors = syncServerErrors(serverErrors, plan, errors)
  // Deliberate setState during render (derived-state sync): syncServerErrors returns the same object when nothing
  // changed, so this guard fires once per new plan or errors and cannot loop.
  if (nextServerErrors !== serverErrors) setServerErrors(nextServerErrors)

  const focused = focusVersion !== undefined
  const columns = plan.versions.map((choice, index) => ({ choice, index }))
    .filter(({ index }) => !focused || index === focusVersion)
  const shownErrors = editable ? visiblePlanErrors(plan, catalog, nextServerErrors.active, focusVersion) : []
  const lookErrors = errorsFor(shownErrors, 'style_ad', null)
  const footerErrors = shownErrors.filter((error) => error.version === null && !lookErrors.includes(error))
  const canEditWholePlan = editable && !focused
  const canRemove = canEditWholePlan && plan.versions.length > 1

  return (
    <section className="plan-board" aria-label="Plan review">
      <div className="plan-overview">
        <div className="plan-look">
          <h3>Look like</h3>
          <AssetSlot
            id={plan.style_ad}
            item={findItem(catalog, 'references', plan.style_ad)}
            onPick={canEditWholePlan ? () => setPicker({ kind: 'references' }) : undefined}
          />
          <Errors errors={lookErrors} />
        </div>
        <div className="plan-presence">
          <Presence label="In the ad" elements={plan.present} />
          <Presence label="Not in the ad" elements={plan.absent} />
        </div>
      </div>

      <div className="plan-scroll">
        <div
          className="plan-grid"
          role="table"
          aria-label="Version choices"
          style={{ '--plan-columns': Math.max(1, columns.length) } as CSSProperties}
        >
          <div className="plan-row plan-header" role="row">
            <div className="plan-row-label" role="columnheader" aria-label="Choice" />
            {columns.map(({ choice, index }) => (
              <div className="plan-cell" key={index} role="columnheader">
                <strong title={choice.why}>Version {index + 1}</strong>
                {canRemove && (
                  <button className="link-btn plan-link" type="button" onClick={() => onChange(removeVersion(plan, index))}>
                    Remove version
                  </button>
                )}
                <Errors errors={unplacedErrors(shownErrors, index)} />
              </div>
            ))}
          </div>
          {ROWS.map((row) => (
            <div className="plan-row" role="row" key={row}>
              <div className="plan-row-label" role="rowheader" title={LAYOUT_ROWS.includes(row) ? undefined : plan.why}>{row}</div>
              {columns.map(({ index }) => (
                <div className="plan-cell" role="cell" key={index}>
                  <VersionCell
                    plan={plan}
                    index={index}
                    row={row}
                    catalog={catalog}
                    onChange={editable ? onChange : undefined}
                    openPicker={setPicker}
                  />
                  <Errors errors={errorsFor(shownErrors, ROW_FIELDS[row], index)} />
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>

      {editable && (
        <footer className="plan-footer">
          <Errors errors={footerErrors} />
          <div className="plan-footer-actions">
            {canEditWholePlan && plan.versions.length < MAX_VERSIONS && (
              <button className="link-btn plan-link" type="button" onClick={() => onChange(addVersion(plan))}>
                Add version
              </button>
            )}
            <div className="plan-submit-actions">
              {focused && onCancel && <button className="link-btn plan-link" type="button" onClick={onCancel}>Cancel</button>}
              <button
                className="plan-submit"
                type="button"
                disabled={submitting || shownErrors.length > 0}
                onClick={onSubmit}
              >
                {submitting && <Loader2 className="plan-spinner" size={16} aria-hidden="true" />}
                {submitLabel(plan.versions.length, focusVersion)}
              </button>
            </div>
          </div>
        </footer>
      )}

      {editable && picker && (
        <AssetPicker
          kind={picker.kind}
          items={catalog?.[picker.kind] ?? null}
          loadError={loadError}
          onRetry={retry}
          {...pickerSelection(plan, picker)}
          onPick={(item, colour) => onChange(applyAssetPick(plan, picker, item, colour))}
          onClose={() => setPicker(null)}
        />
      )}
    </section>
  )
}

function Presence({ label, elements }: { label: string; elements: string[] }) {
  return (
    <div className="plan-presence-group">
      <h3>{label}</h3>
      <div className="plan-chips">
        {elements.length === 0 && <span className="plan-empty">None</span>}
        {elements.map((element, index) => <span className="chip" key={index}>{element.replaceAll('_', ' ')}</span>)}
      </div>
    </div>
  )
}

function Errors({ errors }: { errors: PlanError[] }) {
  if (!errors.length) return null
  return (
    <ul className="plan-errors">
      {errors.map(({ field, message }) => <li key={JSON.stringify([field, message])}>{message}</li>)}
    </ul>
  )
}

interface AssetSlotProps {
  id: string | null
  item?: CatalogItem
  colour?: string
  empty?: string
  pickLabel?: 'Add' | 'Change'
  onPick?: () => void
  onRemove?: () => void
}

function AssetSlot({ id, item, colour, empty = 'None', pickLabel, onPick, onRemove }: AssetSlotProps) {
  return (
    <div className="plan-slot">
      {item
        ? <AssetPreview item={item} colour={colour} />
        : <span className="plan-empty picker-name" title={id || undefined}>{id || empty}</span>}
      {(onPick || onRemove) && (
        <div className="plan-actions">
          {onPick && <button type="button" className="link-btn plan-link" onClick={onPick}>{pickLabel ?? (id ? 'Change' : 'Add')}</button>}
          {onRemove && <button type="button" className="link-btn plan-link" onClick={onRemove}>Remove</button>}
        </div>
      )}
    </div>
  )
}

interface VersionCellProps {
  plan: Plan
  index: number
  row: keyof typeof ROW_FIELDS
  catalog: Catalog | null
  onChange?: (plan: Plan) => void
  openPicker: (target: PickerTarget) => void
}

function VersionCell({ plan, index, row, catalog, onChange, openPicker }: VersionCellProps) {
  const choice = plan.versions[index]
  const editable = onChange !== undefined

  function editSlot<K extends keyof VersionPlan>(key: K, value: VersionPlan[K]) {
    onChange?.(setSlot(plan, index, key, value))
  }

  switch (row) {
    case 'Background':
      return (
        <AssetSlot
          id={choice.background_id}
          item={findItem(catalog, 'backgrounds', choice.background_id)}
          empty="Plain white"
          onPick={editable ? () => openPicker({ kind: 'backgrounds', version: index }) : undefined}
          onRemove={editable && choice.background_id !== null ? () => editSlot('background_id', null) : undefined}
        />
      )
    case 'Bloom':
      return (
        <BloomSlot
          bloom={choice.bloom}
          item={findItem(catalog, 'blooms', choice.bloom?.asset_id ?? null)}
          onPick={editable ? () => openPicker({ kind: 'blooms', version: index }) : undefined}
          onChange={editable ? (bloom) => editSlot('bloom', bloom) : undefined}
        />
      )
    case 'Logo':
      return (
        <AssetSlot
          id={choice.logo_id}
          item={findItem(catalog, 'logos', choice.logo_id)}
          pickLabel="Change"
          onPick={editable ? () => openPicker({ kind: 'logos', version: index }) : undefined}
        />
      )
    case 'Main picture':
      return (
        <PictureSlot
          picture={choice.picture}
          item={findItem(catalog, 'illustrations', choice.picture.asset_id)}
          onPick={editable ? () => openPicker({ kind: 'illustrations', version: index }) : undefined}
          onChange={editable ? (picture) => editSlot('picture', picture) : undefined}
        />
      )
    case 'Product screens':
    case 'Charms': {
      const screens = row === 'Product screens'
      const key = screens ? 'product_ui_ids' : 'charm_ids'
      const kind = screens ? 'product_ui' : 'charms'
      const ids = choice[key]
      return (
        <AssetList
          ids={ids}
          kind={kind}
          catalog={catalog}
          max={screens ? MAX_PRODUCT_UI : MAX_CHARMS}
          onPick={editable ? (position) => openPicker({ kind, version: index, index: position }) : undefined}
          onRemove={onChange && ((position) => onChange(removeListAsset(plan, { kind, version: index, index: position })))}
        />
      )
    }
    case 'Headline':
    case 'Body':
    case 'Button': {
      const field = COPY_FIELDS[row]
      return (
        <CopySlot
          field={field}
          label={row}
          value={choice.text[field]}
          onChange={onChange && ((value) => onChange(setCopy(plan, index, field, value)))}
        />
      )
    }
  }
}

interface BloomSlotProps {
  bloom: BloomChoice | null
  item?: CatalogItem
  onPick?: () => void
  onChange?: (bloom: BloomChoice | null) => void
}

function BloomSlot({ bloom, item, onPick, onChange }: BloomSlotProps) {
  return (
    <div className="plan-stack">
      <AssetSlot
        id={bloom?.asset_id ?? null}
        item={item}
        colour={bloom?.colour}
        onPick={onPick}
        onRemove={bloom && onChange ? () => onChange(null) : undefined}
      />
      {bloom && onChange && (
        <>
          {item && <ColourSwatches item={item} selected={bloom.colour} onPick={(colour) => onChange({ ...bloom, colour })} />}
          <select
            className="plan-control"
            aria-label="Bloom role"
            value={bloom.role}
            onChange={(event) => onChange({ ...bloom, role: event.target.value })}
          >
            {!BLOOM_ROLES.some((role) => role === bloom.role) && <option value={bloom.role} disabled>Pick a role</option>}
            {BLOOM_ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
          </select>
        </>
      )}
      {bloom && !onChange && <span className="plan-value">{[bloom.colour, bloom.role].filter(Boolean).join(' · ')}</span>}
    </div>
  )
}

const PICTURE_SOURCES = { illustration: 'Kit illustration', generate: 'Generate', none: 'None' } as const
const PICTURE_KINDS = { photo: 'Photo', object: 'Object', illustration: 'Illustration' } as const

interface PictureSlotProps {
  picture: PictureChoice
  item?: CatalogItem
  onPick?: () => void
  onChange?: (picture: PictureChoice) => void
}

function PictureSlot({ picture, item, onPick, onChange }: PictureSlotProps) {
  return (
    <div className="plan-stack">
      {onChange
        ? (
          <select
            className="plan-control"
            aria-label="Main picture source"
            value={picture.source}
            onChange={(event) => onChange({ ...picture, source: event.target.value as PictureChoice['source'] })}
          >
            {Object.entries(PICTURE_SOURCES).map(([source, label]) => <option key={source} value={source}>{label}</option>)}
          </select>
        )
        : <span className={picture.source === 'none' ? 'plan-empty' : 'plan-value'}>{PICTURE_SOURCES[picture.source]}</span>}
      {picture.source === 'illustration' && (
        <AssetSlot id={picture.asset_id} item={item} onPick={onPick} />
      )}
      {picture.source === 'generate' && (
        onChange
          ? (
            <>
              <textarea
                className="plan-control"
                aria-label="Describe the picture"
                placeholder="Describe the picture"
                value={picture.prompt ?? ''}
                onChange={(event) => onChange({ ...picture, prompt: event.target.value })}
              />
              <select
                className="plan-control"
                aria-label="Picture kind"
                value={picture.kind}
                onChange={(event) => onChange({ ...picture, kind: event.target.value as PictureChoice['kind'] })}
              >
                {Object.entries(PICTURE_KINDS).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
              </select>
            </>
          )
          : (
            <>
              <span className="plan-value">{PICTURE_KINDS[picture.kind]}</span>
              <span className="plan-value">{picture.prompt?.trim() ? picture.prompt : 'None'}</span>
            </>
          )
      )}
    </div>
  )
}

interface AssetListProps {
  ids: string[]
  kind: Extract<CatalogKind, 'product_ui' | 'charms'>
  catalog: Catalog | null
  max: number
  onPick?: (index: number) => void
  onRemove?: (index: number) => void
}

function AssetList({ ids, kind, catalog, max, onPick, onRemove }: AssetListProps) {
  return (
    <div className="plan-stack">
      {ids.length === 0 && <span className="plan-empty">None</span>}
      {ids.map((id, index) => (
        <AssetSlot
          key={index}
          id={id}
          item={findItem(catalog, kind, id)}
          pickLabel="Change"
          onPick={onPick && (() => onPick(index))}
          onRemove={onRemove && (() => onRemove(index))}
        />
      ))}
      {onPick && ids.length < max && (
        <button className="link-btn plan-link" type="button" onClick={() => onPick(ids.length)}>Add</button>
      )}
    </div>
  )
}

const COPY_FIELDS = { Headline: 'headline', Body: 'body', Button: 'cta' } as const
const COPY_PLACEHOLDERS: Record<keyof AdText, string> = {
  headline: 'Add a headline',
  body: 'No body text',
  cta: 'No button',
}

interface CopySlotProps {
  field: keyof AdText
  label: string
  value: string | null
  onChange?: (value: string) => void
}

function CopySlot({ field, label, value, onChange }: CopySlotProps) {
  if (!onChange) {
    if (value?.trim()) return <span className="plan-value">{value}</span>
    return <span className="plan-empty">{field === 'cta' ? 'No button' : 'None'}</span>
  }
  const props = {
    className: 'plan-control',
    'aria-label': label,
    placeholder: COPY_PLACEHOLDERS[field],
    value: value ?? '',
  }
  return field === 'cta'
    ? <input {...props} onChange={(event) => onChange(event.target.value)} />
    : <textarea {...props} rows={field === 'headline' ? 2 : undefined} onChange={(event) => onChange(event.target.value)} />
}
