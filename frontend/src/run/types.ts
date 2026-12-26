/** makeIt v2 run model. Mirrors backend/v2/schema.py field for field; change both together. */

export type Mode = 'guided' | 'auto'
export type Quality = 'low' | 'medium' | 'high'
export type StepStatus = 'pending' | 'running' | 'waiting' | 'done' | 'error' | 'skipped'
export type RunStatus = 'running' | 'waiting_answers' | 'waiting_plan' | 'done' | 'error' | 'interrupted'
export type PictureSource = 'illustration' | 'generate' | 'none'
export type PictureKind = 'photo' | 'object' | 'illustration'
export type RedoFrom = 'plan' | 'picture' | 'compose' | 'adjust'
export type ArtifactKind = 'image' | 'text' | 'json'

export const MAX_VERSIONS = 4
export const MAX_PRODUCT_UI = 2
export const MAX_CHARMS = 3

/** What a model call is for (ModelCall.purpose). Mirrors schema.PURPOSES. */
export const PURPOSES = [
  'plan.background', 'plan.highlights', 'copy.rewrite', 'picture', 'compose', 'adjust', 'layers', 'review',
] as const
export const BLOOM_ROLES = ['behind the main picture', 'mask around the photo', 'accent at an edge'] as const
export const STOPPED = 'Stopped when the server restarted'

export interface RunSettings {
  mode: Mode
  versions: number // 1..MAX_VERSIONS
  quality: Quality
  image_model: string | null // null = the registry default
  replay: string | null // recording id: no keys, no spend
}

export const DEFAULT_SETTINGS: RunSettings = {
  mode: 'guided',
  versions: 3,
  quality: 'medium',
  image_model: null,
  replay: null,
}

export interface Artifact {
  name: string
  url: string
  kind: ArtifactKind
  label: string
}

export interface ModelCall {
  id: string
  purpose: string
  step: string
  provider: string
  model: string
  params: Record<string, unknown>
  inputs: Artifact[]
  outputs: Artifact[]
  started_at: number // epoch seconds
  secs: number | null
  tokens_in: number | null
  tokens_out: number | null
  cost_usd: number | null
  error: string | null
  replayed: boolean
}

export interface StepRecord {
  id: string
  label: string
  status: StepStatus
  started_at: number | null // epoch seconds
  secs: number | null
  detail: string
  error: string | null
  calls: ModelCall[]
  outputs: Artifact[]
}

export interface BloomChoice {
  asset_id: string
  colour: string
  role: string
}

export interface PictureChoice {
  source: PictureSource
  asset_id: string | null
  prompt: string | null
  kind: PictureKind
}

export interface AdText {
  headline: string // '' = the director gave none; the board asks for one
  body: string | null
  cta: string | null
}

export interface VersionPlan {
  background_id: string | null
  bloom: BloomChoice | null
  logo_id: string
  picture: PictureChoice
  product_ui_ids: string[]
  charm_ids: string[]
  text: AdText
  why: string
}

export interface Plan {
  versions: VersionPlan[]
  style_ad: string | null
  present: string[]
  absent: string[]
  questions: string[]
  answers: string[] | null
  why: string // content director's reason (picture, screens, charms, copy)
  notes: string[] // what the importer changed
}

/** field = dotted path inside one VersionPlan ("bloom.colour", "product_ui_ids.1", "text.headline");
 *  whole-plan problems use version null and "versions" | "style_ad". See schema.PlanError. */
export interface PlanError {
  version: number | null // 0-based; null = whole plan
  field: string
  message: string
}

export interface Review {
  fixed: string[]
  issues: string[]
  suggestions: string[]
}

export interface Attempt {
  n: number
  from_step: RedoFrom
  instruction: string | null
  based_on: number | null
  plan: VersionPlan
  status: 'running' | 'done' | 'error'
  steps: StepRecord[]
  picture: Artifact | null
  image: Artifact | null
  design_id: string | null
  review: Review | null
  layers: 'pending' | 'ready' | 'failed'
  created_at: number
}

export interface VersionRecord {
  index: number
  attempts: Attempt[]
  current: number // the try shown and opened: set to n when try n starts, and by "Use this one"
}

export interface RunRecord {
  id: string
  seq: number
  created_at: number
  updated_at: number
  status: RunStatus
  settings: RunSettings
  brief: string
  source: Artifact
  size: string | null
  steps: StepRecord[]
  plan: Plan | null
  versions: VersionRecord[]
  error: string | null
}

export interface RunSummary {
  id: string
  created_at: number
  updated_at: number
  status: RunStatus
  brief: string
  source_url: string
  thumbnail: string | null
  versions: number
  cost_usd: number | null
}

export interface CatalogItem {
  id: string
  name: string
  url: string
  colours: Record<string, string> | null
}

export type CatalogKind = 'backgrounds' | 'blooms' | 'logos' | 'illustrations' | 'product_ui' | 'charms' | 'references'
export type Catalog = Record<CatalogKind, CatalogItem[]>

export interface ModelStep {
  step: string
  provider: string
  model: string
  ready: boolean
  missing: string[]
}

export interface ModelsInfo {
  steps: ModelStep[]
  image_models: string[]
  recordings: string[]
}
