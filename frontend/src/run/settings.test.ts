import { describe, expect, it } from 'vitest'
import { DETAIL_OPTIONS, loadSettings, offeredSettings, parseSettings, saveSettings, SETTINGS_KEY } from './settings'
import { DEFAULT_SETTINGS, MAX_VERSIONS, type ModelsInfo, type RunSettings } from './types'

function memoryStorage(initial: Record<string, string> = {}): Pick<Storage, 'getItem' | 'setItem'> {
  const items = new Map(Object.entries(initial))
  return {
    getItem: (key) => items.get(key) ?? null,
    setItem: (key, value) => { items.set(key, value) },
  }
}

const models: ModelsInfo = { steps: [], image_models: ['image-model'], recordings: ['recording-id'] }
const customSettings: RunSettings = {
  mode: 'auto', versions: 2, quality: 'high', image_model: 'image-model', replay: 'recording-id',
}

describe('settings persistence', () => {
  it('loads defaults from empty storage', () => {
    expect(loadSettings(memoryStorage())).toEqual(DEFAULT_SETTINGS)
  })

  it('loads defaults when JSON is corrupt', () => {
    expect(loadSettings(memoryStorage({ 'makeit:run-settings': '{' }))).toEqual(DEFAULT_SETTINGS)
  })

  it('loads defaults when storage throws', () => {
    expect(loadSettings({ getItem: () => { throw new Error('Storage unavailable') } })).toEqual(DEFAULT_SETTINGS)
  })

  it('defaults invalid fields independently', () => {
    expect(parseSettings({ mode: 'auto', quality: 'bad', image_model: '', replay: ' ' })).toEqual({
      ...DEFAULT_SETTINGS, mode: 'auto',
    })
    expect(parseSettings({ mode: false, quality: 'low', image_model: 'image-model', replay: 4 })).toEqual({
      ...DEFAULT_SETTINGS, quality: 'low', image_model: 'image-model',
    })
    expect(parseSettings(null)).toEqual(DEFAULT_SETTINGS)
  })

  it.each([
    [0, 1],
    [9, MAX_VERSIONS],
    [2.7, 2],
    ['3', DEFAULT_SETTINGS.versions],
    [null, DEFAULT_SETTINGS.versions],
    [NaN, DEFAULT_SETTINGS.versions],
  ])('reads a version count of %s as %s', (versions, expected) => {
    expect(parseSettings({ versions }).versions).toBe(expected)
  })

  it('round trips every field under the exact storage key', () => {
    const storage = memoryStorage()
    expect(SETTINGS_KEY).toBe('makeit:run-settings')
    saveSettings(customSettings, storage)
    expect(storage.getItem('makeit:run-settings')).toBe(JSON.stringify(customSettings))
    expect(loadSettings(storage)).toEqual(customSettings)
  })

  it('ignores a storage write failure', () => {
    expect(() => saveSettings(customSettings, { setItem: () => { throw new Error('Quota exceeded') } })).not.toThrow()
  })
})

describe('offered settings', () => {
  it('clears unknown models and recordings independently', () => {
    expect(offeredSettings({ ...customSettings, image_model: 'retired' }, models)).toEqual({
      ...customSettings, image_model: null,
    })
    expect(offeredSettings({ ...customSettings, replay: 'removed' }, models)).toEqual({
      ...customSettings, replay: null,
    })
  })

  it('keeps models and recordings in the catalog', () => {
    expect(offeredSettings(customSettings, models)).toEqual(customSettings)
  })

  it('clears model and replay settings while the catalog is unavailable', () => {
    expect(offeredSettings(customSettings, null)).toEqual({ ...customSettings, image_model: null, replay: null })
  })

  it('maps detail labels to quality in display order', () => {
    expect(DETAIL_OPTIONS).toEqual([
      { quality: 'low', label: 'draft (cheaper)' },
      { quality: 'medium', label: 'standard' },
      { quality: 'high', label: 'best' },
    ])
  })
})
