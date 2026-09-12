import { describe, expect, it } from 'vitest'
import { draftReducer, initialDraft, updateRecord } from './draft'
import type { DraftEnvelope } from './types'

const envelope: DraftEnvelope = { revision: 3, release: { id: 'draft', config: { plugin: ['unknown'], provider: { team: { custom: { nested: true }, name: 'old' } } }, rules: {}, skills: {} } }

describe('draft reducer', () => {
  it('preserves unrelated and unknown provider fields on a targeted update', () => {
    let state = draftReducer(initialDraft, { type: 'loaded', value: envelope })
    state = draftReducer(state, { type: 'config', update: (config) => updateRecord(config, 'provider', 'team', { ...(config.provider as Record<string, object>).team, name: 'new' }) })
    expect(state.envelope?.release.config).toEqual({ plugin: ['unknown'], provider: { team: { custom: { nested: true }, name: 'new' } } })
    expect(state.dirty).toBe(true)
  })

  it('does not let an async fetch overwrite unsaved edits', () => {
    let state = draftReducer(initialDraft, { type: 'loaded', value: envelope })
    state = draftReducer(state, { type: 'config', update: (config) => ({ ...config, model: 'team/a' }) })
    state = draftReducer(state, { type: 'loaded', value: { ...envelope, revision: 4 } })
    expect(state.envelope?.revision).toBe(3)
    expect(state.envelope?.release.config.model).toBe('team/a')
  })

  it('retains local changes and marks a CAS conflict', () => {
    let state = draftReducer(initialDraft, { type: 'loaded', value: envelope })
    state = draftReducer(state, { type: 'config', update: (config) => ({ ...config, model: 'team/a' }) })
    state = draftReducer(state, { type: 'conflict' })
    expect(state.conflict).toBe(true)
    expect(state.dirty).toBe(true)
    expect(state.envelope?.release.config.model).toBe('team/a')
  })

  it('clears dirty state only after the server returns its new revision', () => {
    let state = draftReducer(initialDraft, { type: 'loaded', value: envelope })
    state = draftReducer(state, { type: 'config', update: (config) => ({ ...config, model: 'team/a' }) })
    const saved = { revision: 4, release: state.envelope!.release }
    state = draftReducer(state, { type: 'saved', value: saved, submitted: saved.release })
    expect(state.dirty).toBe(false)
    expect(state.envelope?.revision).toBe(4)
  })

  it('preserves edits made while an earlier save is in flight', () => {
    let state = draftReducer(initialDraft, { type: 'loaded', value: envelope })
    const submitted = { ...envelope.release, config: { ...envelope.release.config, model: 'team/a' } }
    state = draftReducer(state, { type: 'replace', release: submitted })
    const later = { ...submitted, rules: { later: 'keep me' } }
    state = draftReducer(state, { type: 'replace', release: later })
    state = draftReducer(state, { type: 'saved', value: { revision: 4, release: submitted }, submitted })
    expect(state.envelope).toEqual({ revision: 4, release: later })
    expect(state.dirty).toBe(true)
    expect(JSON.parse(state.baseline)).toEqual(submitted)
  })
})
