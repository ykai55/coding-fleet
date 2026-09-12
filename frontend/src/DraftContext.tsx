import { createContext, useContext, useEffect, useReducer, useRef, useState, type ReactNode } from 'react'
import { Alert, Button, Snackbar } from '@mui/material'
import { api, ApiError, json } from './api'
import { draftReducer, initialDraft, type DraftState } from './draft'
import type { DraftEnvelope, JsonObject, Release } from './types'
import { validateReleaseLimits } from './files'

interface DraftValue extends DraftState {
  setRelease: (release: Release) => void
  updateConfig: (update: (config: JsonObject) => JsonObject) => void
  save: () => Promise<DraftEnvelope>
  reload: () => Promise<void>
  loadRelease: (id: string) => Promise<void>
  current: () => DraftState
  reportConflict: () => void
  saving: boolean
}

const Context = createContext<DraftValue | null>(null)

export function DraftProvider({ children, enabled = true }: { children: ReactNode; enabled?: boolean }) {
  const [state, dispatch] = useReducer(draftReducer, initialDraft)
  const stateRef = useRef(state)
  stateRef.current = state
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function reload(force = false) {
    try { dispatch({ type: 'loaded', value: await api<DraftEnvelope>('/fleet/api/draft'), force }) }
    catch (reason) { setError(reason instanceof Error ? reason.message : '草稿加载失败') }
  }

  useEffect(() => { if (enabled) void reload() }, [enabled])
  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => { if (state.dirty) { event.preventDefault(); event.returnValue = '' } }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [state.dirty])
  useEffect(() => {
    if (!('BroadcastChannel' in window)) return
    const channel = new BroadcastChannel('coding-fleet-draft')
    channel.onmessage = (event) => { if (typeof event.data?.revision === 'number') dispatch({ type: 'remote', revision: event.data.revision }) }
    return () => channel.close()
  }, [])

  async function save() {
    const submitted = stateRef.current.envelope
    if (!submitted) throw new Error('草稿尚未加载')
    setSaving(true); setError('')
    try {
      validateReleaseLimits(submitted.release)
      const value = await api<DraftEnvelope>('/fleet/api/draft', json('PUT', submitted))
      dispatch({ type: 'saved', value, submitted: submitted.release })
      if ('BroadcastChannel' in window) { const channel = new BroadcastChannel('coding-fleet-draft'); channel.postMessage({ revision: value.revision }); channel.close() }
      return value
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) dispatch({ type: 'conflict' })
      else setError(reason instanceof Error ? reason.message : '保存失败')
      throw reason
    } finally { setSaving(false) }
  }

  async function loadRelease(id: string) {
    const release = await api<Release>(`/fleet/api/releases/${encodeURIComponent(id)}`)
    dispatch({ type: 'replace', release: { ...release, id: 'draft' } })
  }

  const value: DraftValue = { ...state, saving, setRelease: (release) => dispatch({ type: 'replace', release }), updateConfig: (update) => dispatch({ type: 'config', update }), save, reload: () => reload(true), loadRelease, current: () => stateRef.current, reportConflict: () => dispatch({ type: 'conflict' }) }
  return <Context.Provider value={value}>{children}
    <Snackbar open={Boolean(error)} autoHideDuration={6000} onClose={() => setError('')}><Alert severity="error" onClose={() => setError('')}>{error}</Alert></Snackbar>
    <Snackbar open={state.remoteRevision !== null}><Alert severity="warning" action={<Button color="inherit" onClick={() => { if (!state.dirty || window.confirm('确认放弃本页未保存修改并加载服务器最新版？')) void reload(true) }}>加载最新版</Button>}>其他标签页保存了 revision {state.remoteRevision}。发布前必须刷新到最新版。</Alert></Snackbar>
    <Snackbar open={state.conflict}><Alert severity="error" action={<Button color="inherit" onClick={() => { if (window.confirm('确认放弃本页未保存修改并加载服务器最新版？')) void reload(true) }}>加载最新版</Button>}>草稿版本冲突，服务器未接受本次保存。本页修改仍保留。</Alert></Snackbar>
  </Context.Provider>
}

export function useDraft() {
  const value = useContext(Context)
  if (!value) throw new Error('DraftProvider missing')
  return value
}
