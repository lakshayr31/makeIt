import { useState } from 'react'
import { Image as ImageIcon, Loader2, X } from 'lucide-react'
import type { RedoFrom, RunRecord, VersionRecord } from './types'
import type { StepRef } from './format'
import {
  aspectRatio, attemptError, brandCheck, canAdjust, canNewPicture, canUse, CORE_STEPS,
  editableHint, editableLabel, isBusy, pickForCurrent, redrawFrom, shownAttempt, stepChips,
  triesLabel, tryHint,
} from './cardView'
import './versions.css'

/** One version's result: image, brand check, editable status, tries and their actions (docs/v2/tdd.md §6.4).
 *  Every action names the try it starts from. */
export interface VersionCardProps {
  run: RunRecord
  version: VersionRecord
  /** Open the inspector on one of this version's steps. */
  onOpenStep: (ref: StepRef) => void
  /** "New picture" (from 'picture') or "Redraw ad" (from 'compose', same picture), from try `basedOn`. */
  onRedo: (from: Extract<RedoFrom, 'picture' | 'compose'>, basedOn: number) => Promise<void>
  /** "Adjust": redraw try `basedOn` with one typed change. */
  onAdjust: (instruction: string, basedOn: number) => Promise<void>
  /** "Change choices": open this version's column (prefilled from try `basedOn`); the parent redraws on submit. */
  onChangePlan: (basedOn: number) => void
  /** "Use this one": make try n the one this version opens with. */
  onUse: (attempt: number) => Promise<void>
}

export function VersionCard({ run, version, onOpenStep, onRedo, onAdjust, onChangePlan, onUse }: VersionCardProps) {
  const [pick, setPick] = useState<{ currentWhenPicked: number; attempt: number } | null>(null)
  const [adjust, setAdjust] = useState<{ attempt: number; text: string } | null>(null)
  const [actionPending, setActionPending] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const picked = pickForCurrent(version, pick)
  // Discard the selection so it can't reappear if Use this one later restores the old current try.
  if (pick && picked === null) setPick(null)
  const shown = shownAttempt(version, picked)
  if (adjust && adjust.attempt !== shown?.n) setAdjust(null)

  const busy = isBusy(version)
  // `disabled` blocks starting another action: core work is in flight on this version, or this card's own request
  // has not returned yet. `making` drives the placeholder spinner, so it ignores a pending click (nothing is drawn yet)
  // but also covers no try yet and a shown try still running after its core steps.
  const disabled = busy || actionPending
  const making = busy || !shown || shown.status === 'running'
  const runningLabel = shown?.steps.find((step) => step.status === 'running' && CORE_STEPS.includes(step.id))?.label
  const failure = shown?.status === 'error'
  const failureMessage = failure ? attemptError(shown) : null
  const review = brandCheck(shown?.review ?? null)
  const adjusting = adjust !== null && adjust.attempt === shown?.n
  const versionTitle = `Version ${version.index + 1}`

  async function perform(action: () => Promise<void>) {
    if (disabled) return
    setActionPending(true)
    setActionError(null)
    try {
      await action()
    } catch (error) {
      setActionError((error instanceof Error ? error.message : String(error)) || 'Action failed')
    } finally {
      setActionPending(false)
    }
  }

  return (
    <article className="vc-card">
      <header className="vc-header">
        <h2>{versionTitle}</h2>
        {busy && shown?.image && (
          <span className="vc-making" role="status"><Loader2 className="spin" size={15} aria-hidden="true" /> Making…</span>
        )}
      </header>

      {shown?.image ? (
        <img className="vc-image" src={shown.image.url} alt={`${versionTitle} · try ${shown.n}`} />
      ) : (
        <div className="vc-placeholder" style={{ aspectRatio: aspectRatio(run.size) }}>
          {making ? (
            <span className="vc-making" role="status">
              <Loader2 className="spin" size={20} aria-hidden="true" /> {runningLabel || 'Making…'}
            </span>
          ) : <ImageIcon size={24} aria-hidden="true" />}
        </div>
      )}

      {shown && (
        <>
          <div className="vc-tries-header">
            <h3>{triesLabel(version, shown)}</h3>
            {canUse(version, shown) && (
              <button type="button" className="vc-button" disabled={disabled} onClick={() => void perform(() => onUse(shown.n))}>
                Use this one
              </button>
            )}
          </div>
          <div className="vc-tries">
            {version.attempts.map((attempt) => {
              const hint = tryHint(attempt)
              const current = attempt.n === version.current
              return (
                <button
                  key={attempt.n}
                  type="button"
                  className="vc-try"
                  title={hint}
                  aria-label={current ? `${hint} · current` : hint}
                  aria-pressed={attempt.n === shown.n}
                  data-current={current}
                  onClick={() => setPick({ currentWhenPicked: version.current, attempt: attempt.n })}
                >
                  {attempt.image ? <img src={attempt.image.url} alt="" /> : <ImageIcon size={16} aria-hidden="true" />}
                </button>
              )
            })}
          </div>

          <div className="vc-summary">
            {review && (
              <span className="vc-review" title={review.title || 'Brand check'}>
                <span className={review.issues > 0 ? 'vc-error' : undefined}>{review.issuesLabel}</span>
                <span>{review.fixed} fixed</span>
              </span>
            )}
            <span title={editableHint(shown)}>{editableLabel(shown)}</span>
          </div>

          <div className="vc-steps" aria-label="Steps">
            {stepChips(version, shown).map(({ ref, label, status, title }) => (
              <button
                key={ref.stepId}
                type="button"
                className={`vc-step vc-step-${status}`}
                aria-label={`${label} · ${status}`}
                title={title || undefined}
                onClick={() => onOpenStep(ref)}
              >
                {label}
              </button>
            ))}
          </div>

          {failure && (
            <div className="vc-error" role="alert">
              <strong>Couldn't make this version</strong>
              {failureMessage && <p>{failureMessage}</p>}
            </div>
          )}
          <div className="vc-actions">
            {!failure && (
              <>
                {shown.design_id && (
                  <a className="vc-button vc-primary" href={disabled ? undefined : `#/design/${shown.design_id}`} role="link" aria-disabled={disabled || undefined}>
                    Open in editor
                  </a>
                )}
                {canAdjust(shown) && (
                  <button
                    type="button"
                    className="vc-button"
                    aria-expanded={adjusting}
                    disabled={disabled}
                    onClick={() => setAdjust({ attempt: shown.n, text: adjust?.text ?? '' })}
                  >
                    Adjust
                  </button>
                )}
                {canNewPicture(shown) && (
                  <button type="button" className="vc-button" disabled={disabled} onClick={() => void perform(() => onRedo('picture', shown.n))}>
                    New picture
                  </button>
                )}
              </>
            )}
            <button
              type="button"
              className="vc-button"
              disabled={disabled}
              onClick={() => void perform(() => onRedo(redrawFrom(shown), shown.n))}
            >
              Redraw ad
            </button>
            {!failure && (
              <button type="button" className="vc-button" disabled={disabled} onClick={() => onChangePlan(shown.n)}>
                Change choices
              </button>
            )}
          </div>
          {!failure && adjusting && (
            <form
              className="vc-adjust"
              onKeyDown={(event) => {
                if (event.key !== 'Escape') return
                event.stopPropagation()
                setAdjust(null)
              }}
              onSubmit={(event) => {
                event.preventDefault()
                const instruction = adjust.text.trim()
                if (!instruction || !canAdjust(shown)) return
                void perform(async () => {
                  await onAdjust(instruction, shown.n)
                  setAdjust(null)
                })
              }}
            >
              <input
                autoFocus
                aria-label="Adjust"
                placeholder="headline: Doing your own books?"
                value={adjust.text}
                disabled={disabled}
                onChange={(event) => setAdjust({ attempt: shown.n, text: event.target.value })}
              />
              <button type="submit" className="vc-button vc-primary" disabled={disabled || !adjust.text.trim()}>Adjust</button>
              <button type="button" className="vc-icon-button" title="Cancel" aria-label="Cancel" disabled={disabled} onClick={() => setAdjust(null)}>
                <X size={16} aria-hidden="true" />
              </button>
            </form>
          )}
        </>
      )}
      {actionError && <p className="vc-error" role="alert">{actionError}</p>}
    </article>
  )
}
