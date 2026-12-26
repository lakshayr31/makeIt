import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, answerRun, approveRun, getCatalog, redoVersion, retryRun, savePlan, useAttempt } from './api'
import type { StepRef } from './format'
import { PlanBoard } from './PlanBoard'
import { StepInspector } from './StepInspector'
import { Timeline } from './Timeline'
import { VersionCard } from './VersionCard'
import { focusDraft, runView, summaryPlan, type Banner } from './runView'
import type { Catalog, Plan, PlanError, RunRecord } from './types'
import { useRun } from './useRun'
import './run.css'

const noop = () => {}

function requestError(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Request failed. Try again.'
}

function QuestionsForm({ runId, questions }: { runId: string; questions: string[] }) {
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const answers = questions.map((_, index) => String(data.get(String(index)) ?? ''))
    setSubmitting(true)
    setError(null)
    try {
      await answerRun(runId, answers)
    } catch (error) {
      setError(requestError(error))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form className="run-questions" onSubmit={submit}>
      <fieldset disabled={submitting}>
        {questions.map((question, index) => (
          <label key={index}>
            {question}
            <input name={String(index)} type="text" />
          </label>
        ))}
        <button className="run-action" type="submit">Continue</button>
      </fieldset>
      {error && <p className="run-error" role="alert">{error}</p>}
    </form>
  )
}

interface PlanEditorProps {
  initialPlan: Plan
  catalog: Catalog | null
  focusVersion?: number
  onCancel?: () => void
  onSave: (draft: Plan) => Promise<PlanError[]>
}

function PlanEditor({ initialPlan, catalog, focusVersion, onCancel, onSave }: PlanEditorProps) {
  // This editor remounts on entry so streamed snapshots cannot replace unsaved edits.
  const [draft, setDraft] = useState(initialPlan)
  const [fieldErrors, setFieldErrors] = useState<PlanError[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)

  function change(plan: Plan) {
    setDraft(plan)
    setFieldErrors([])
    setSaveError(null)
  }

  async function submit() {
    setSubmitting(true)
    setSaveError(null)
    try {
      setFieldErrors(await onSave(draft))
    } catch (error) {
      setSaveError(requestError(error))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      {saveError && <p className="run-error" role="alert">{saveError}</p>}
      <PlanBoard
        plan={draft} catalog={catalog} editable focusVersion={focusVersion} errors={fieldErrors}
        onChange={change} onSubmit={submit} onCancel={onCancel} submitting={submitting}
      />
    </>
  )
}

function RetryBanner({ runId, banner }: { runId: string; banner: Banner }) {
  const [retrying, setRetrying] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function retry() {
    setRetrying(true)
    setError(null)
    try {
      await retryRun(runId)
    } catch (error) {
      setError(requestError(error))
    } finally {
      setRetrying(false)
    }
  }

  return (
    <div className={`run-banner run-banner-${banner.kind}`}>
      <div role="alert">{banner.text}</div>
      <button className="run-action" type="button" onClick={retry} disabled={retrying}>{banner.action}</button>
      {error && <p className="run-error" role="alert">{error}</p>}
    </div>
  )
}

interface RunResultsProps {
  run: RunRecord
  catalog: Catalog | null
  onOpenStep: (ref: StepRef) => void
  onNotice: (message: string) => void
}

function RunResults({ run, catalog, onOpenStep, onNotice }: RunResultsProps) {
  const [focus, setFocus] = useState<{ version: number; basedOn: number; initialPlan: Plan } | null>(null)

  function changeChoices(version: number, basedOn: number) {
    const initialPlan = focusDraft(run, version, basedOn)
    if (initialPlan) setFocus({ version, basedOn, initialPlan })
    else onNotice('Could not find choices for that try.')
  }

  async function cardAction(action: () => Promise<{ errors: PlanError[] } | void>) {
    try {
      const errors = (await action())?.errors
      if (errors?.length) onNotice(errors.map((error) => error.message).join('\n'))
    } catch (error) {
      onNotice(requestError(error))
    }
  }

  if (focus) {
    const { version, basedOn, initialPlan } = focus
    return (
      <PlanEditor
        initialPlan={initialPlan} catalog={catalog} focusVersion={version}
        onCancel={() => setFocus(null)}
        onSave={async (draft) => {
          const result = await redoVersion(run.id, version, 'plan', { plan: draft.versions[version], basedOn })
          if (result.attempt !== null) setFocus((active) => active === focus ? null : active)
          return result.errors
        }}
      />
    )
  }

  const plan = summaryPlan(run)
  return (
    <>
      {plan && (
        <details className="run-choices">
          <summary>Choices</summary>
          <PlanBoard plan={plan} catalog={catalog} editable={false} onChange={noop} onSubmit={noop} />
        </details>
      )}
      <div className="run-versions">
        {run.versions.map((version) => (
          <VersionCard
            key={version.index} run={run} version={version} onOpenStep={onOpenStep}
            onRedo={(from, basedOn) => cardAction(() => redoVersion(run.id, version.index, from, { basedOn }))}
            onAdjust={(instruction, basedOn) => cardAction(() => redoVersion(run.id, version.index, 'adjust', { instruction, basedOn }))}
            onUse={(attempt) => cardAction(async () => { await useAttempt(run.id, version.index, attempt) })}
            onChangePlan={(basedOn) => changeChoices(version.index, basedOn)}
          />
        ))}
      </div>
    </>
  )
}

export function RunPage({ runId }: { runId: string }) {
  const { run, notFound, now } = useRun(runId)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [inspector, setInspector] = useState<StepRef | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    getCatalog().then((catalog) => {
      if (!cancelled) setCatalog(catalog)
    }).catch(() => {})
    return () => { cancelled = true }
  }, [])

  const view = run && runView(run, now)

  return (
    <div className="home run-page">
      <header className="header">
        <button className="logo run-logo" type="button" onClick={() => (window.location.hash = '#/')}>
          makeIt
        </button>
        {run && view && (
          <>
            <h1 className="run-title">{view.title}</h1>
            <div className="run-totals">
              <span title={view.live ? 'From start to now' : 'From start to the last change'}>{view.totalTime}</span>
              {view.cost && <span>{view.cost}</span>}
              {run.settings.replay != null && <span className="run-replay" title={run.settings.replay}>Replay</span>}
            </div>
          </>
        )}
      </header>
      {run && view ? (
        <div className="run-layout">
          <aside className="run-sidebar">
            <img className="run-source" src={run.source.url} alt={run.source.label || 'Source ad'} />
            <Timeline groups={view.groups} selected={inspector} onOpenStep={setInspector} />
          </aside>
          <main className="run-main">
            {view.banner && <RetryBanner runId={runId} banner={view.banner} />}
            {notice && (
              <div className="run-banner run-banner-error">
                <div role="alert">{notice}</div>
                <button className="run-action" type="button" onClick={() => setNotice(null)}>Dismiss</button>
              </div>
            )}
            {view.stage === 'questions' && run.plan && <QuestionsForm runId={runId} questions={run.plan.questions} />}
            {view.stage === 'plan' && run.plan && (
              <PlanEditor
                initialPlan={run.plan} catalog={catalog}
                onSave={async (draft) => {
                  const saved = await savePlan(runId, draft)
                  if (saved.run !== null) await approveRun(runId)
                  return saved.errors
                }}
              />
            )}
            {view.stage === 'results' && (
              <RunResults run={run} catalog={catalog} onOpenStep={setInspector} onNotice={setNotice} />
            )}
            {view.stage === 'starting' && <p className="run-placeholder" role="status">Starting…</p>}
          </main>
        </div>
      ) : (
        <main className="run-loading">
          {notFound ? (
            <><p>Ad set not found</p><a href="#/">Back home</a></>
          ) : <p className="run-placeholder" role="status">Starting…</p>}
        </main>
      )}
      {run && inspector && <StepInspector run={run} stepRef={inspector} onClose={() => setInspector(null)} />}
    </div>
  )
}
