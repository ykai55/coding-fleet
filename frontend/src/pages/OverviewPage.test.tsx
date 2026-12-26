import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { OverviewPage } from './OverviewPage'
import type { Me } from '../types'

const apiMock = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({
  api: apiMock,
  json: (method: string, body: unknown) => ({ method, body: JSON.stringify(body) }),
}))
afterEach(cleanup)

const me: Me = { id: 'a'.repeat(32), username: 'jun', admin: false, disabled: false, created_at: '', csrf: 'csrf', instance_url: '/' }

it.each([false, true])('guides an unprovisioned account to an administrator (admin=%s)', async (admin) => {
  apiMock.mockReset().mockImplementation((path: string) => Promise.resolve(
    path === '/fleet/api/system' ? { ready: true } : path === '/fleet/api/users' ? [] : { status: 'missing' },
  ))
  render(<OverviewPage me={{ ...me, admin }} />)
  await screen.findByText(/开发机尚未开通/)
  expect(screen.getByText(admin ? /账号与实例/ : /请联系管理员/)).toBeInTheDocument()
  for (const name of ['启动', '停止', '重启']) expect(screen.getByRole('button', { name })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '启动' }))
  expect(apiMock.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false)
})

it('allows a configured instance without a container to start', async () => {
  apiMock.mockReset().mockImplementation((path: string) => Promise.resolve(
    path === '/fleet/api/system' ? { ready: true } : { status: 'missing', cpu: 2, memory_mb: 2048, disk_gb: 20 },
  ))
  render(<OverviewPage me={me} />)
  const start = await screen.findByRole('button', { name: '启动' })
  expect(start).toBeEnabled()
  expect(screen.queryByText(/开发机尚未开通/)).not.toBeInTheDocument()
  fireEvent.click(start)
  await waitFor(() => expect(apiMock).toHaveBeenCalledWith(`/fleet/api/instances/${me.id}/start`, { method: 'POST', body: '{}' }))
})
