import { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyProviderDefault, buildMcpValue, buildPromptValue, parseMcpForm, ProviderDialog, removeProviderFromConfig } from './ConfigPages'
import type { Provider } from '../types'

afterEach(cleanup)

const providers: Record<string, Provider> = {
  A: { name: 'Provider A', npm: '@ai-sdk/openai', options: { baseURL: 'https://a.test' }, models: { alpha: { name: 'Alpha' } } },
  B: { name: 'Provider B', npm: '@ai-sdk/anthropic', options: { baseURL: 'https://b.test' }, models: { beta: { name: 'Beta' } } },
}

function ProviderHarness() {
  const [editing, setEditing] = useState<string | null>(null)
  return <>
    <button onClick={() => setEditing('__new__')}>创建</button>
    <button onClick={() => setEditing('A')}>编辑 A</button>
    <button onClick={() => setEditing('B')}>编辑 B</button>
    {editing && <ProviderDialog
      key={editing}
      open
      id={editing === '__new__' ? '' : editing}
      provider={editing === '__new__' ? undefined : providers[editing]}
      defaultModel={editing === 'A' ? 'A/alpha' : ''}
      error=""
      onClose={() => setEditing(null)}
      onSave={vi.fn()}
    />}
  </>
}

describe('ProviderDialog state lifecycle', () => {
  it('initializes from each target and discards cancelled edits before reopen', () => {
    render(<ProviderHarness />)
    fireEvent.click(screen.getByText('创建'))
    fireEvent.change(screen.getByLabelText('显示名称'), { target: { value: 'unsaved create' } })
    fireEvent.click(screen.getByText('取消'))

    fireEvent.click(screen.getByText('编辑 A'))
    expect(screen.getByDisplayValue('A')).toBeDisabled()
    expect(screen.getByLabelText('显示名称')).toHaveValue('Provider A')
    expect(screen.getByLabelText('模型 ID（每行一个）')).toHaveValue('alpha')
    fireEvent.click(screen.getByText('取消'))

    fireEvent.click(screen.getByText('编辑 B'))
    expect(screen.getByDisplayValue('B')).toBeDisabled()
    expect(screen.getByLabelText('显示名称')).toHaveValue('Provider B')
    fireEvent.change(screen.getByLabelText('显示名称'), { target: { value: 'unsaved B' } })
    fireEvent.click(screen.getByText('取消'))
    fireEvent.click(screen.getByText('编辑 B'))
    expect(screen.getByLabelText('显示名称')).toHaveValue('Provider B')
  })
})

describe('OpenCode payload builders', () => {
  it('clears only a default model owned by the edited provider', () => {
    expect(applyProviderDefault({ model: 'A/alpha', unknown: true }, 'A', '')).toEqual({ unknown: true })
    expect(applyProviderDefault({ model: 'B/beta', unknown: true }, 'A', '')).toEqual({ model: 'B/beta', unknown: true })
  })

  it('clears the global default model when its provider is removed', () => {
    const result = removeProviderFromConfig({ model: 'A/alpha', provider: { A: providers.A, B: providers.B }, unknown: true }, 'A')
    expect(result.clearedDefault).toBe(true)
    expect(result.config).toEqual({ provider: { B: providers.B }, unknown: true })
  })

  it('writes command.template, never command.prompt, and preserves unknown fields', () => {
    const result = buildPromptValue('command', { prompt: 'legacy wrong field', unknown: { keep: true } }, { description: 'Deploy', template: 'deploy $ARGUMENTS', mode: '', model: '', agent: 'build' })
    expect(result).toEqual({ description: 'Deploy', template: 'deploy $ARGUMENTS', agent: 'build', unknown: { keep: true } })
    expect(result).not.toHaveProperty('prompt')
  })

  it('keeps agent.prompt separate from command.template', () => {
    const result = buildPromptValue('agent', { unknown: 1 }, { description: '', template: 'base prompt', mode: 'primary', model: 'team/model', agent: '' })
    expect(result).toMatchObject({ prompt: 'base prompt', mode: 'primary', model: 'team/model', unknown: 1 })
    expect(result).not.toHaveProperty('template')
  })

  it('represents remote OAuth auto, disabled, and configured without ambiguity', () => {
    const base = { oauth: { clientId: 'existing' }, unknown: true }
    const fields = { kind: 'remote' as const, enabled: true, url: 'https://mcp.test', headers: {}, command: [], environment: {}, oauthConfig: { clientId: 'new' } }
    expect(buildMcpValue(base, { ...fields, oauthMode: 'auto' })).not.toHaveProperty('oauth')
    expect(buildMcpValue(base, { ...fields, oauthMode: 'disabled' }).oauth).toBe(false)
    expect(buildMcpValue(base, { ...fields, oauthMode: 'configured' }).oauth).toEqual({ clientId: 'new' })
  })

  it('removes every remote-only field when switching MCP to local', () => {
    const result = buildMcpValue({ url: 'https://old', headers: { token: 'old' }, oauth: false, unknown: 1 }, { kind: 'local', enabled: true, url: '', headers: {}, command: ['node', 'server.js'], environment: { MODE: 'safe' }, oauthMode: 'auto', oauthConfig: {} })
    expect(result).toEqual({ type: 'local', enabled: true, command: ['node', 'server.js'], environment: { MODE: 'safe' }, unknown: 1 })
  })

  it('does not parse hidden MCP fields for the selected mode', () => {
    const common = { advanced: '{"unknown":true}', enabled: true, url: 'https://mcp.test', headers: '{}', command: 'node\nserver.js', environment: '{}', oauthMode: 'auto' as const, oauthConfig: '{invalid' }
    expect(parseMcpForm({ ...common, kind: 'remote', oauthMode: 'disabled', environment: '{invalid' }).oauth).toBe(false)
    expect(parseMcpForm({ ...common, kind: 'remote', oauthMode: 'auto' })).not.toHaveProperty('oauth')
    expect(parseMcpForm({ ...common, kind: 'local', headers: '{invalid' })).toMatchObject({ type: 'local', command: ['node', 'server.js'] })
  })
})
