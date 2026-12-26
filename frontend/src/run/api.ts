import type {
  Catalog,
  ModelsInfo,
  Plan,
  PlanError,
  RedoFrom,
  RunRecord,
  RunSettings,
  RunSummary,
  VersionPlan,
} from './types'

/** Thin client for the v2 run API (docs/v2/tdd.md §5). Every call throws ApiError on a non-2xx reply. */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly body: unknown = null,
  ) {
    super(message)
  }
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = parseJson(await res.text())
  if (!res.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : null
    throw new ApiError(res.status, typeof detail === 'string' ? detail : `Request failed (${res.status})`, data)
  }
  return data as T
}

// A failing proxy or server can answer in plain text ("Internal Server Error"); read that as no body, so the
// caller sees "Request failed (500)" rather than a JSON syntax error.
function parseJson(text: string): unknown {
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return null
  }
}

export interface NewRun {
  image: string | null // data URL; null only when settings.replay is set
  brief: string
  settings: RunSettings
}

export const createRun = (run: NewRun) => call<{ id: string }>('POST', '/api/runs', run)
export const listRuns = () => call<RunSummary[]>('GET', '/api/runs')
export const getRun = (id: string) => call<RunRecord>('GET', `/api/runs/${id}`)
export const answerRun = (id: string, answers: string[]) => call<RunRecord>('POST', `/api/runs/${id}/answers`, { answers })
export const approveRun = (id: string) => call<RunRecord>('POST', `/api/runs/${id}/approve`)
export const retryRun = (id: string) => call<RunRecord>('POST', `/api/runs/${id}/retry`)
export const getCatalog = () => call<Catalog>('GET', '/api/catalog')
export const getModels = () => call<ModelsInfo>('GET', '/api/models')

/** Save an edited plan. A plan that fails validation comes back as errors (HTTP 422), not a throw. */
export async function savePlan(id: string, plan: Plan): Promise<{ run: RunRecord; errors: [] } | { run: null; errors: PlanError[] }> {
  try {
    return { run: await call<RunRecord>('PUT', `/api/runs/${id}/plan`, plan), errors: [] }
  } catch (err) {
    if (err instanceof ApiError && err.status === 422 && isPlanErrors(err.body)) return { run: null, errors: err.body.errors }
    throw err
  }
}

/** A new try for one version. `plan` is required when from === 'plan'; `instruction` when from === 'adjust'.
 *  `basedOn` = the try to redraw/adjust from (default: the version's current try).
 *  Returns the new try's n, or the plan errors (HTTP 422, field paths as in PlanError) without throwing. */
export async function redoVersion(
  id: string,
  version: number,
  from: RedoFrom,
  opts: { plan?: VersionPlan; instruction?: string; basedOn?: number } = {},
): Promise<{ attempt: number; errors: [] } | { attempt: null; errors: PlanError[] }> {
  try {
    const { attempt } = await call<{ attempt: number }>('POST', `/api/runs/${id}/versions/${version}/redo`, {
      from,
      plan: opts.plan ?? null,
      instruction: opts.instruction ?? null,
      based_on: opts.basedOn ?? null,
    })
    return { attempt, errors: [] }
  } catch (err) {
    if (err instanceof ApiError && err.status === 422 && isPlanErrors(err.body)) return { attempt: null, errors: err.body.errors }
    throw err
  }
}

export const useAttempt = (id: string, version: number, attempt: number) =>
  call<RunRecord>('POST', `/api/runs/${id}/versions/${version}/use`, { attempt })

/** Follow a run: the server sends the whole record on connect and after every change. Returns an unsubscribe. */
export function watchRun(id: string, onRun: (run: RunRecord) => void, onLost?: () => void): () => void {
  const es = new EventSource(`/api/runs/${id}/events`)
  es.onmessage = (m) => onRun(JSON.parse(m.data) as RunRecord)
  es.onerror = () => {
    if (es.readyState === EventSource.CLOSED) onLost?.()
  }
  return () => es.close()
}

function isPlanErrors(body: unknown): body is { errors: PlanError[] } {
  return !!body && typeof body === 'object' && Array.isArray((body as { errors?: unknown }).errors)
}
