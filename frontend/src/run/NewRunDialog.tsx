import { useEffect, useId, useRef, useState } from 'react'
import { ImagePlus, Loader2, X } from 'lucide-react'
import { createRun, getModels } from './api'
import { DETAIL_OPTIONS, loadSettings, offeredSettings, saveSettings } from './settings'
import { MAX_VERSIONS, type ModelsInfo, type RunSettings } from './types'
import { useImageInput } from './useImageInput'
import './home-runs.css'

const MODES = [
  { value: 'guided', label: 'Check choices before drawing', title: 'Stops after planning so you can change every choice' },
  { value: 'auto', label: 'Draw straight away', title: 'Only stops if the art director has a question' },
] as const
const VERSIONS = Array.from({ length: MAX_VERSIONS }, (_, i) => i + 1)

// Accessing localStorage itself can throw before any storage method is called.
const storage: Pick<Storage, 'getItem' | 'setItem'> = {
  getItem: (key) => window.localStorage.getItem(key),
  setItem: (key, value) => window.localStorage.setItem(key, value),
}

/** onQuickFlow: open the shipped one-step dialog (UploadDialog) instead; it stays reachable from here. */
export function NewRunDialog({ onClose, onQuickFlow }: { onClose: () => void; onQuickFlow?: () => void }) {
  const [settings, setSettings] = useState(() => loadSettings(storage))
  const [models, setModels] = useState<ModelsInfo | null>(null)
  const [brief, setBrief] = useState('')
  const [starting, setStarting] = useState(false)
  const [startError, setStartError] = useState<string | null>(null)
  const titleId = useId()
  const closeButton = useRef<HTMLButtonElement>(null)
  const input = useImageInput({ onEscape: onClose, disabled: starting })
  const offered = offeredSettings(settings, models)
  const needsImage = !input.image && !offered.replay
  const canStart = !starting && !input.reading && !needsImage

  useEffect(() => {
    let open = true
    getModels().then((info) => {
      if (open) setModels(info)
    }).catch(() => {
      // The default model is still available without a catalog.
    })
    return () => { open = false }
  }, [])

  useEffect(() => {
    const trigger = document.activeElement
    closeButton.current?.focus()
    return () => {
      if (trigger instanceof HTMLElement) trigger.focus()
    }
  }, [])

  function changeSettings(patch: Partial<RunSettings>) {
    const next = { ...settings, ...patch }
    setSettings(next)
    saveSettings(next, storage)
  }

  async function start() {
    if (!canStart) return
    setStarting(true)
    setStartError(null)
    try {
      const { id } = await createRun({ image: input.image, brief: brief.trim(), settings: offered })
      window.location.hash = `#/run/${id}`
      onClose()
    } catch (error) {
      setStartError(error instanceof Error ? error.message : "Couldn't start the ad set.")
      setStarting(false)
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(event) => {
      if (!starting && event.target === event.currentTarget) onClose()
    }}>
      <div
        className={`modal nr-dialog${input.dragging ? ' nr-dragging' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        {...input.dropHandlers}
      >
        <div className="modal-head">
          <h3 id={titleId}>Create from an ad</h3>
          <button ref={closeButton} className="icon-btn" title="Close" onClick={onClose} disabled={starting}>
            <X size={18} />
          </button>
        </div>

        {input.image ? (
          <div className="nr-preview">
            <img src={input.image} alt="Source ad" />
            <button className="icon-btn" title="Remove image" onClick={input.clear} disabled={starting}>
              <X size={16} />
            </button>
          </div>
        ) : (
          <button className="nr-drop" onClick={input.choose} disabled={starting}>
            <ImagePlus size={20} />
            <strong>Add an ad</strong>
            <span className="muted">Drop, paste (⌘V) or choose a file</span>
          </button>
        )}
        <input ref={input.fileInputRef} type="file" accept="image/*" hidden onChange={input.onFileChange} />
        {input.error && <p className="modal-error" role="alert">{input.error}</p>}

        <textarea
          className="nr-brief"
          rows={3}
          value={brief}
          aria-label="What should change? (optional)"
          placeholder="What should change? (optional)"
          onChange={(event) => setBrief(event.currentTarget.value)}
          disabled={starting}
        />

        <div className="nr-segments" role="group" aria-label="Drawing mode">
          {MODES.map(({ value, label, title }) => (
            <button key={value} title={title} aria-pressed={offered.mode === value}
              onClick={() => changeSettings({ mode: value })} disabled={starting}>
              {label}
            </button>
          ))}
        </div>

        <div className="nr-options">
          <fieldset className="nr-field">
            <legend>Versions</legend>
            <div className="nr-segments">
              {VERSIONS.map((versions) => (
                <button key={versions} aria-pressed={offered.versions === versions}
                  onClick={() => changeSettings({ versions })} disabled={starting}>
                  {versions}
                </button>
              ))}
            </div>
          </fieldset>

          <fieldset className="nr-field">
            <legend>Detail</legend>
            <div className="nr-segments">
              {DETAIL_OPTIONS.map(({ quality, label }) => (
                <button key={quality} aria-pressed={offered.quality === quality}
                  onClick={() => changeSettings({ quality })} disabled={starting}>
                  {label}
                </button>
              ))}
            </div>
          </fieldset>

          <label className="nr-field">
            Image model
            <select value={offered.image_model ?? ''} disabled={starting}
              onChange={(event) => changeSettings({ image_model: event.currentTarget.value || null })}>
              <option value="">Default</option>
              {models?.image_models.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>

          {!!models?.recordings.length && (
            <label className="nr-field" title="Answers every model call from a recorded run: no keys, no spend">
              Replay a recording
              <select value={offered.replay ?? ''} disabled={starting}
                onChange={(event) => changeSettings({ replay: event.currentTarget.value || null })}>
                <option value="">Off</option>
                {models.recordings.map((id) => <option key={id} value={id}>{id}</option>)}
              </select>
            </label>
          )}
        </div>

        {startError && <p className="modal-error" role="alert">{startError}</p>}
        <div className="nr-actions">
          {onQuickFlow && (
            <button className="nr-quick" type="button" onClick={onQuickFlow} disabled={starting}
              title="The original flow: straight to finished ads, no plan board">
              Quick create
            </button>
          )}
          {needsImage && <span className="muted">Add an ad</span>}
          <button className="upload-btn nr-start" onClick={start} disabled={!canStart} aria-busy={starting}>
            {starting && <Loader2 size={16} className="spin" />}
            Start
          </button>
        </div>
      </div>
    </div>
  )
}
