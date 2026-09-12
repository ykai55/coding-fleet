import type { DraftEnvelope, JsonObject, Release } from './types'

export interface DraftState {
  envelope: DraftEnvelope | null
  baseline: string
  dirty: boolean
  conflict: boolean
  remoteRevision: number | null
}

export type DraftAction =
  | { type: 'loaded'; value: DraftEnvelope; force?: boolean }
  | { type: 'replace'; release: Release }
  | { type: 'config'; update: (config: JsonObject) => JsonObject }
  | { type: 'saved'; value: DraftEnvelope; submitted: Release }
  | { type: 'conflict' }
  | { type: 'remote'; revision: number }

export const initialDraft: DraftState = { envelope: null, baseline: '', dirty: false, conflict: false, remoteRevision: null }

const serialized = (value: Release) => JSON.stringify(value)

export function draftReducer(state: DraftState, action: DraftAction): DraftState {
  if (action.type === 'loaded') {
    if (state.dirty && !action.force) return state
    return { envelope: action.value, baseline: serialized(action.value.release), dirty: false, conflict: false, remoteRevision: null }
  }
  if (action.type === 'replace') {
    if (!state.envelope) return state
    return { ...state, envelope: { ...state.envelope, release: action.release }, dirty: serialized(action.release) !== state.baseline, conflict: false }
  }
  if (action.type === 'config') {
    if (!state.envelope) return state
    const release = { ...state.envelope.release, config: action.update(state.envelope.release.config) }
    return { ...state, envelope: { ...state.envelope, release }, dirty: serialized(release) !== state.baseline, conflict: false }
  }
  if (action.type === 'saved') {
    if (!state.envelope) return state
    const editedWhileSaving = serialized(state.envelope.release) !== serialized(action.submitted)
    return {
      envelope: { revision: action.value.revision, release: editedWhileSaving ? state.envelope.release : action.value.release },
      baseline: serialized(action.value.release),
      dirty: editedWhileSaving,
      conflict: false,
      remoteRevision: null,
    }
  }
  if (action.type === 'conflict') return { ...state, conflict: true }
  return action.revision > (state.envelope?.revision ?? -1) ? { ...state, remoteRevision: action.revision } : state
}

export function putStableRecord<T>(records: Record<string, T>, originalId: string | null, id: string, value: T) {
  if (originalId && originalId !== id) throw new Error('已有条目的稳定 ID 不能修改')
  if (!originalId && Object.hasOwn(records, id)) throw new Error('该 ID 已存在')
  return { ...records, [id]: value }
}

export function updateRecord(config: JsonObject, key: string, id: string, value: unknown | undefined): JsonObject {
  const existing = typeof config[key] === 'object' && config[key] !== null && !Array.isArray(config[key]) ? config[key] as JsonObject : {}
  const next = { ...existing }
  if (value === undefined) delete next[id]
  else next[id] = value
  return { ...config, [key]: next }
}
