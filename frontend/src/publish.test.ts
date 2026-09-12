import { describe, expect, it, vi } from 'vitest'
import { ApiError } from './api'
import { publishDraftRevision } from './publish'

describe('atomic draft publication', () => {
  it('uses the revision-CAS draft publish route and exact payload', async () => {
    const request = vi.fn().mockResolvedValue({ id: 'v2' })
    await publishDraftRevision({ revision: 7, id: 'v2', activate: true }, request)
    expect(request).toHaveBeenCalledWith('/fleet/api/draft/publish', {
      method: 'POST', body: JSON.stringify({ revision: 7, id: 'v2', activate: true }),
    })
  })

  it('does not hide a stale revision conflict', async () => {
    const conflict = new ApiError('草稿已更新', 409)
    const request = vi.fn().mockRejectedValue(conflict)
    await expect(publishDraftRevision({ revision: 6, id: 'v2', activate: false }, request)).rejects.toBe(conflict)
  })
})
