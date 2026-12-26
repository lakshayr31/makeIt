import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getRun, retryRun } from './api'

function reply(body: string, status: number) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status })))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('call', () => {
  it('turns a plain-text error reply into an ApiError with the status, not a JSON syntax error', async () => {
    reply('Internal Server Error', 500)
    const error = await getRun('run').catch((caught: unknown) => caught)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 500, message: 'Request failed (500)', body: null })
  })

  it('uses the server detail as the message', async () => {
    reply('{"detail":"x"}', 409)
    const error = await retryRun('run').catch((caught: unknown) => caught)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 409, message: 'x', body: { detail: 'x' } })
  })

  it('returns a JSON reply as it came', async () => {
    const run = { id: 'run', seq: 3, versions: [] }
    reply(JSON.stringify(run), 200)
    await expect(getRun('run')).resolves.toEqual(run)
  })
})
