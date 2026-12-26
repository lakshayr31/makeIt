import { useEffect, useId, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { filterItems } from './planEdit'
import type { CatalogItem, CatalogKind } from './types'
import './plan.css'

export interface AssetPickerProps {
  kind: CatalogKind
  items: CatalogItem[] | null
  loadError: string | null
  onRetry: () => void
  selected: string | null
  selectedColour?: string | null
  onPick: (item: CatalogItem, colour?: string) => void
  onClose: () => void
}

const TITLES: Record<CatalogKind, string> = {
  backgrounds: 'Choose a background',
  blooms: 'Choose a bloom',
  logos: 'Choose a logo',
  illustrations: 'Choose an illustration',
  product_ui: 'Choose a product screen',
  charms: 'Choose a charm',
  references: 'Choose the look',
}

const SWATCH_COLOURS = new Map([
  ['blue', '#3699e6'],
  ['green', '#8bd6aa'],
  ['lightblue', '#a1d8f5'],
  ['navy', '#283b66'],
  ['pink', '#f5a9cb'],
  ['purple', '#bca8ea'],
  ['yellow', '#f5d480'],
])

export function AssetPreview({ item, colour }: { item: CatalogItem; colour?: string | null }) {
  const colours = item.colours
  const url = colours && colour != null && Object.hasOwn(colours, colour) ? colours[colour] : item.url
  return (
    <>
      <span className="picker-thumbnail">
        <img src={url} alt="" loading="lazy" />
      </span>
      <span className="picker-name" title={item.name}>{item.name}</span>
    </>
  )
}

interface ColourSwatchesProps {
  item: CatalogItem
  selected?: string | null
  onPick: (colour: string) => void
}

export function ColourSwatches({ item, selected, onPick }: ColourSwatchesProps) {
  const colours = Object.keys(item.colours ?? {})
  if (!colours.length) return null
  return (
    <div className="picker-swatches" role="group" aria-label={`${item.name} colours`}>
      {colours.map((colour) => (
        <button
          key={colour}
          type="button"
          className="picker-swatch"
          title={colour}
          aria-label={colour}
          aria-pressed={selected === colour}
          style={{ backgroundColor: SWATCH_COLOURS.get(colour) ?? colour }}
          onClick={() => onPick(colour)}
        />
      ))}
    </div>
  )
}

export function AssetPicker({ kind, items, loadError, onRetry, selected, selectedColour, onPick, onClose }: AssetPickerProps) {
  const [query, setQuery] = useState('')
  const dialogRef = useRef<HTMLDialogElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const titleId = useId()

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    dialog.showModal()
    searchRef.current?.focus()
    return () => dialog.close()
  }, [])

  function close() {
    dialogRef.current?.close()
    onClose()
  }

  function pick(item: CatalogItem, colour?: string) {
    onPick(item, colour)
    close()
  }

  const matches = items && filterItems(items, query)
  return (
    <dialog
      ref={dialogRef}
      className="picker-dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(event) => { if (event.target === event.currentTarget) close() }}
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
    >
      <div className="modal picker-panel">
        <div className="modal-head">
          <h3 id={titleId}>{TITLES[kind]}</h3>
          <button type="button" className="icon-btn" aria-label="Close" onClick={close}>
            <X size={18} aria-hidden="true" />
          </button>
        </div>
        <input
          ref={searchRef}
          className="picker-search"
          type="search"
          placeholder="Search by name"
          aria-label="Search by name"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        {loadError && (
          <div className="picker-status">
            <span role="alert" title={loadError}>Couldn't load the kit</span>
            <button type="button" className="link-btn" onClick={onRetry}>Retry</button>
          </div>
        )}
        {!loadError && !items && <p className="picker-status" role="status">Loading the kit…</p>}
        {items?.length === 0 && <p className="picker-status">No pieces of this kind in the kit</p>}
        {!!items?.length && matches?.length === 0 && <p className="picker-status" role="status">No matches</p>}
        {!!matches?.length && (
          <div className="picker-grid">
            {matches.map((item) => {
              const current = item.id === selected
              const colour = kind === 'blooms' && current ? selectedColour : undefined
              return (
                <div className="picker-tile" key={item.id}>
                  <button
                    type="button"
                    className="picker-choice"
                    aria-pressed={current}
                    onClick={() => pick(item)}
                  >
                    <AssetPreview item={item} colour={colour} />
                  </button>
                  {kind === 'blooms' && (
                    <ColourSwatches item={item} selected={colour} onPick={(next) => pick(item, next)} />
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </dialog>
  )
}
