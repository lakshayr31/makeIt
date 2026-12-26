import { useEffect, useId, useState } from 'react'
import { X } from 'lucide-react'
import type { Artifact, ModelCall, RunRecord } from './types'
import { callsCost, fmtCost, fmtSecs, resolveStep, stepSecs, stepTitle, type StepRef } from './format'
import './inspector.css'

/** Drawer showing exactly what went into and came out of one step (docs/v2/tdd.md §6.3).
 *  It re-reads the step from every new `run` snapshot (format.resolveStep), so it updates while the step runs. */
export interface StepInspectorProps {
  run: RunRecord
  stepRef: StepRef
  onClose: () => void
}

// Cache in-flight reads as well as finished ones: several calls can point at the same file.
const artifactText = new Map<string, Promise<string>>()

function loadArtifactText(url: string): Promise<string> {
  const cached = artifactText.get(url)
  if (cached) return cached
  const request = fetch(url).then((response) => {
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    return response.text()
  }).catch((error: unknown) => {
    artifactText.delete(url)
    throw error
  })
  artifactText.set(url, request)
  return request
}

function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

function TextArtifact({ artifact }: { artifact: Artifact }) {
  const { kind, url } = artifact
  const [file, setFile] = useState<{ text: string } | { failed: true } | null>(null)
  const [copyStatus, setCopyStatus] = useState<'copied' | 'failed' | null>(null)

  useEffect(() => {
    let mounted = true
    void loadArtifactText(url).then(
      (text) => { if (mounted) setFile({ text: kind === 'json' ? prettyJson(text) : text }) },
      () => { if (mounted) setFile({ failed: true }) },
    )
    return () => { mounted = false }
  }, [kind, url])

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text)
      setCopyStatus('copied')
    } catch {
      setCopyStatus('failed')
    }
  }

  const text = file && 'text' in file ? file.text : null
  return (
    <div className="si-file">
      <div className="si-file-heading">
        <span>{artifact.label || artifact.name}</span>
        {text !== null && (
          <button type="button" onClick={() => void copy(text)}>{copyStatus === 'copied' ? 'Copied' : 'Copy'}</button>
        )}
      </div>
      {text !== null && <pre>{text}</pre>}
      {!file && <p className="si-empty">Loading…</p>}
      {file && 'failed' in file && <p className="si-error" role="alert">Couldn't load this file</p>}
      {copyStatus === 'failed' && <p className="si-error" role="alert">Couldn't copy this file</p>}
    </div>
  )
}

function Artifacts({ title, artifacts }: { title: string; artifacts: Artifact[] }) {
  if (!artifacts.length) return null
  return (
    <section className="si-section">
      <h3>{title}</h3>
      <div className="si-artifacts">
        {artifacts.map((artifact, index) => {
          const key = `${artifact.kind}:${artifact.url}:${index}`
          const label = artifact.label || artifact.name
          return artifact.kind === 'image' ? (
            <a key={key} className="si-thumbnail" href={artifact.url} target="_blank" rel="noreferrer">
              <img src={artifact.url} alt="" />
              <span>{label}</span>
            </a>
          ) : <TextArtifact key={key} artifact={artifact} />
        })}
      </div>
    </section>
  )
}

function CallDetails({ call }: { call: ModelCall }) {
  const secs = fmtSecs(call.secs)
  const cost = fmtCost(call.cost_usd)
  const tokens = [
    call.tokens_in == null ? '' : `in ${call.tokens_in}`,
    call.tokens_out == null ? '' : `out ${call.tokens_out}`,
  ].filter(Boolean).join(' · ')
  const params = Object.entries(call.params)
  const jsonInputs = call.inputs.filter((artifact) => artifact.kind === 'json')
  const jsonOutputs = call.outputs.filter((artifact) => artifact.kind === 'json')
  const hasDeveloperDetails = params.length > 0 || !!tokens || jsonInputs.length > 0 || jsonOutputs.length > 0

  return (
    <div className="si-call-details">
      <section className="si-section">
        <h3>Model</h3>
        <p>{call.provider} · {call.model}</p>
        {call.replayed && <div className="si-chips"><span className="si-param">replayed</span></div>}
      </section>
      <Artifacts title="Inputs" artifacts={call.inputs.filter((artifact) => artifact.kind !== 'json')} />
      <Artifacts title="Output" artifacts={call.outputs.filter((artifact) => artifact.kind !== 'json')} />
      {(secs || cost) && (
        <div className="si-metrics">
          {secs && <span>{secs}</span>}
          {cost && <span>est. {cost}</span>}
        </div>
      )}
      {call.error && <p className="si-error" role="alert">{call.error}</p>}
      {hasDeveloperDetails && (
        <details className="si-dev" key={call.id}>
          <summary>Details for developers</summary>
          {params.length > 0 && (
            <div className="si-chips">
              {params.map(([key, value]) => {
                const param = `${key}: ${typeof value === 'object' ? JSON.stringify(value) : String(value)}`
                return <span className="si-param" key={key} title={param}>{param}</span>
              })}
            </div>
          )}
          {tokens && <div className="si-metrics">{tokens}</div>}
          <Artifacts title="JSON inputs" artifacts={jsonInputs} />
          <Artifacts title="JSON output" artifacts={jsonOutputs} />
        </details>
      )}
    </div>
  )
}

export function StepInspector({ run, stepRef, onClose }: StepInspectorProps) {
  const step = resolveStep(run, stepRef)
  const running = step?.status === 'running'
  const headingId = useId()
  const [now, setNow] = useState(Date.now)
  const [callId, setCallId] = useState<string | null>(null)

  useEffect(() => {
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [onClose])

  useEffect(() => {
    if (!running) return
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [running])

  const secs = step ? fmtSecs(stepSecs(step, now)) : ''
  const cost = step ? fmtCost(callsCost(step.calls)) : ''
  const call = step?.calls.find((item) => item.id === callId)
    ?? step?.calls.find((item) => item.error)
    ?? step?.calls[0]
  const outputs = step?.outputs ?? []
  const jsonOutputs = outputs.filter((artifact) => artifact.kind === 'json')

  return (
    <aside className="si-drawer" role="dialog" aria-labelledby={headingId}>
      <header className="si-header">
        <div className="si-heading">
          <h2 id={headingId}>{stepTitle(run, stepRef)}</h2>
          <button type="button" className="si-close" title="Close" aria-label="Close" onClick={onClose} autoFocus>
            <X size={20} aria-hidden="true" />
          </button>
        </div>
        {step && (
          <div className="si-metrics">
            <span className={`si-status si-status-${step.status}`}>{step.status}</span>
            {secs && <span>{secs}</span>}
            {cost && <span>est. {cost}</span>}
          </div>
        )}
        {step?.detail && <p className="si-detail">{step.detail}</p>}
        {step?.error && <p className="si-error" role="alert">{step.error}</p>}
      </header>

      <div className="si-body">
        {(!step || step.status === 'pending') && <p className="si-empty">Not started</p>}
        {step && step.calls.length > 1 && (
          <ul className="si-calls" aria-label="Calls">
            {step.calls.map((item) => (
              <li key={item.id}>
                <button type="button" aria-pressed={item.id === call?.id} onClick={() => setCallId(item.id)}>
                  {[item.purpose, item.model, fmtSecs(item.secs)].filter(Boolean).join(' · ')}
                </button>
              </li>
            ))}
          </ul>
        )}
        {call && <CallDetails call={call} />}
        <Artifacts title="Step outputs" artifacts={outputs.filter((artifact) => artifact.kind !== 'json')} />
        {jsonOutputs.length > 0 && (
          <details className="si-dev">
            <summary>Details for developers</summary>
            <Artifacts title="Step outputs" artifacts={jsonOutputs} />
          </details>
        )}
      </div>
    </aside>
  )
}
