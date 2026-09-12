import { StrictMode } from 'react'
import { cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LoginPage } from './LoginPage'

afterEach(() => { cleanup(); document.querySelector('meta[name="csrf-token"]')?.remove(); vi.unstubAllGlobals() })

describe('login challenge lifecycle', () => {
  it('uses the challenge embedded in the login shell without fetching another', async () => {
    const meta = document.createElement('meta'); meta.name = 'csrf-token'; meta.content = 'shell-challenge'; document.head.append(meta)
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    render(<StrictMode><LoginPage onLogin={() => undefined} /></StrictMode>)
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(fetch).not.toHaveBeenCalled()
  })

  it('fetches only one challenge under StrictMode when the shell has no token', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ csrf: 'fresh-challenge' }) })
    vi.stubGlobal('fetch', fetch)
    render(<StrictMode><LoginPage onLogin={() => undefined} /></StrictMode>)
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    expect(fetch).toHaveBeenCalledWith('/fleet/api/login-challenge', expect.objectContaining({ credentials: 'same-origin' }))
  })
})
