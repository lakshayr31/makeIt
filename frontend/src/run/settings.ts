import { DEFAULT_SETTINGS, MAX_VERSIONS, type ModelsInfo, type Quality, type RunSettings } from './types'

export const SETTINGS_KEY = 'makeit:run-settings'

export const DETAIL_OPTIONS: { quality: Quality; label: string }[] = [
  { quality: 'low', label: 'draft (cheaper)' },
  { quality: 'medium', label: 'standard' },
  { quality: 'high', label: 'best' },
]

function nonEmptyString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

export function parseSettings(raw: unknown): RunSettings {
  const fields = raw !== null && typeof raw === 'object'
    ? raw as Partial<Record<keyof RunSettings, unknown>>
    : {}
  const { mode, versions, quality, image_model, replay } = fields
  return {
    mode: mode === 'guided' || mode === 'auto' ? mode : DEFAULT_SETTINGS.mode,
    versions: typeof versions === 'number' && Number.isFinite(versions)
      ? Math.min(MAX_VERSIONS, Math.max(1, Math.trunc(versions)))
      : DEFAULT_SETTINGS.versions,
    quality: quality === 'low' || quality === 'medium' || quality === 'high' ? quality : DEFAULT_SETTINGS.quality,
    image_model: nonEmptyString(image_model) ?? DEFAULT_SETTINGS.image_model,
    replay: nonEmptyString(replay) ?? DEFAULT_SETTINGS.replay,
  }
}

export function loadSettings(storage: Pick<Storage, 'getItem'>): RunSettings {
  try {
    const raw = storage.getItem(SETTINGS_KEY)
    return parseSettings(raw === null ? null : JSON.parse(raw))
  } catch {
    return { ...DEFAULT_SETTINGS }
  }
}

export function saveSettings(settings: RunSettings, storage: Pick<Storage, 'setItem'>): void {
  try {
    storage.setItem(SETTINGS_KEY, JSON.stringify(settings))
  } catch {
    // The dialog keeps its current settings even when storage is unavailable.
  }
}

export function offeredSettings(settings: RunSettings, models: ModelsInfo | null): RunSettings {
  const { image_model, replay } = settings
  return {
    ...settings,
    image_model: image_model !== null && models?.image_models.includes(image_model) ? image_model : null,
    replay: replay !== null && models?.recordings.includes(replay) ? replay : null,
  }
}
