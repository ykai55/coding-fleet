import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AccountsPage } from './AccountsPage'
import type { Me } from '../types'

const apiMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  api: apiMock,
  json: (method: string, body: unknown) => ({ method, body: JSON.stringify(body) }),
}))

const account = { id: 'a'.repeat(32), username: 'alice', admin: false, disabled: false, created_at: '2026-01-01T00:00:00Z' }
const me: Me = { ...account, id: 'b'.repeat(32), username: 'admin', admin: true, csrf: 'csrf', instance_url: '/' }

beforeEach(() => {
  apiMock.mockReset().mockImplementation((path: string, options?: RequestInit) => {
    if (path === '/fleet/api/users' && !options?.method) return Promise.resolve([account])
    if (path === `/fleet/api/instances/${account.id}` && !options?.method) return Promise.resolve({ id: account.id, status: 'running', cpu: 2, memory_mb: 2048, disk_gb: 20 })
    if (path.endsWith('/stats')) return Promise.resolve({ status: 'running', cpu_percent: 1, memory_bytes: 1, memory_limit_bytes: 2, disk_used_bytes: 1, disk_limit_bytes: 2, disk_enforced: true })
    if (path === '/fleet/api/users' && options?.method === 'POST') return Promise.reject(new Error('用户名已存在'))
    if (path === `/fleet/api/instances/${account.id}` && options?.method === 'PUT') return Promise.reject(new Error('实例配置失败'))
    if (path.endsWith('/disable')) return Promise.reject(new Error('账号已禁用但停止实例失败，请重试'))
    return Promise.resolve({})
  })
})
afterEach(cleanup)

it('requires manual provisioning before lifecycle actions and allows starting after configuration is saved', async () => {
  let configured = false
  apiMock.mockImplementation((path: string, options?: RequestInit) => {
    if (path === '/fleet/api/users') return Promise.resolve([account])
    if (path.endsWith('/stats')) return Promise.resolve({ status: 'missing' })
    if (options?.method === 'PUT') configured = true
    return Promise.resolve(configured
      ? { id: account.id, status: 'missing', cpu: 2, memory_mb: 2048, disk_gb: 20 }
      : { id: account.id, status: 'missing' })
  })
  await selectAccount()
  expect(screen.getByText(/开发机尚未开通/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: '资源与操作' }))
  for (const name of ['启动', '停止', '重启', '重建（保留用户目录）']) {
    expect(screen.getByRole('button', { name })).toBeDisabled()
  }
  fireEvent.click(screen.getByRole('button', { name: '启动' }))
  expect(apiMock.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false)
  fireEvent.click(screen.getByRole('tab', { name: '实例配置' }))
  fireEvent.click(screen.getByRole('button', { name: '保存实例配置' }))
  await waitFor(() => expect(screen.queryByText(/开发机尚未开通/)).not.toBeInTheDocument())
  fireEvent.click(screen.getByRole('tab', { name: '资源与操作' }))
  expect(screen.getByRole('button', { name: '启动' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: '启动' }))
  await waitFor(() => expect(apiMock).toHaveBeenCalledWith(`/fleet/api/instances/${account.id}/start`, { method: 'POST', body: '{}' }))
})

async function selectAccount() {
  render(<AccountsPage me={me} />)
  fireEvent.click(await screen.findByRole('button', { name: /alice/ }))
  await screen.findByDisplayValue('2048')
}

describe('account mutation failure state', () => {
  it('enables account creation at eight password characters', () => {
    render(<AccountsPage me={me} />)
    fireEvent.click(screen.getByRole('button', { name: '创建账号' }))
    const dialog = screen.getByRole('dialog')
    const create = within(dialog).getByRole('button', { name: '创建' })
    fireEvent.change(within(dialog).getByLabelText(/用户名/), { target: { value: 'new-user' } })
    fireEvent.change(within(dialog).getByLabelText(/初始密码/), { target: { value: '1234567' } })
    expect(create).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText(/初始密码/), { target: { value: '12345678' } })
    expect(create).toBeEnabled()
  })

  it('enables password reset at eight password characters', async () => {
    await selectAccount()
    fireEvent.click(screen.getByRole('tab', { name: '账号安全' }))
    fireEvent.click(screen.getByRole('button', { name: '重置密码' }))
    const dialog = screen.getByRole('dialog')
    const reset = within(dialog).getByRole('button', { name: '重置' })
    fireEvent.change(within(dialog).getByLabelText(/新密码/), { target: { value: '1234567' } })
    expect(reset).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText(/新密码/), { target: { value: '12345678' } })
    expect(reset).toBeEnabled()
  })

  it('keeps duplicate username dialog and credentials for correction, then clears secret on cancel', async () => {
    render(<AccountsPage me={me} />)
    fireEvent.click(screen.getByRole('button', { name: '创建账号' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(/用户名/), { target: { value: 'alice' } })
    fireEvent.change(within(dialog).getByLabelText(/初始密码/), { target: { value: 'duplicate-pass' } })
    fireEvent.click(within(dialog).getByRole('button', { name: '创建' }))
    await screen.findByText('用户名已存在')
    expect(within(dialog).getByLabelText(/用户名/)).toHaveValue('alice')
    expect(within(dialog).getByLabelText(/初始密码/)).toHaveValue('duplicate-pass')
    fireEvent.click(within(dialog).getByRole('button', { name: '取消' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: '创建账号' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).getByLabelText(/初始密码/)).toHaveValue('')
  })

  it('retains environment replacement opt-in and JSON after a failed quota save', async () => {
    await selectAccount()
    fireEvent.click(screen.getByLabelText('替换全部环境变量'))
    fireEvent.change(screen.getByLabelText('环境变量 JSON'), { target: { value: '{"TEAM":"dev"}' } })
    fireEvent.click(screen.getByRole('button', { name: '保存实例配置' }))
    await screen.findByText('实例配置失败')
    expect(screen.getByLabelText('替换全部环境变量')).toBeChecked()
    expect(screen.getByLabelText('环境变量 JSON')).toHaveValue('{"TEAM":"dev"}')
  })

  it('keeps the disable confirmation open after a partial backend error', async () => {
    await selectAccount()
    fireEvent.click(screen.getByRole('tab', { name: '账号安全' }))
    fireEvent.click(screen.getByRole('button', { name: '禁用账号' }))
    const dialog = screen.getByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: '禁用账号' }))
    await screen.findByText('账号已禁用但停止实例失败，请重试')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
